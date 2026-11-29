"""断档补录派单。

交班核对发现漏抄整点时，把首末记录之间的缺口归并为段，用完整旧记录重演
同钟点同长度的断档：补值后的次日预测与完整记录预测的逐时平均偏差越大，
说明该段对调度影响越大，越先派。无样本可演的段按最早先补。一班最多领一
段；直接补录即计入所领单；过期只退回还缺的整点；单上整点补齐才结案。
"""
from datetime import datetime, timedelta, timezone
from statistics import mean
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from airlock.models import MAX_READINGS, MIN_READINGS, BackfillState
from airlock.smoothing import fit
from airlock.telemetry import control, readings
from infra.config import BACKFILL_TTL_HOURS

STATION = ZoneInfo("Asia/Shanghai")
ORDER_TTL = timedelta(hours=BACKFILL_TTL_HOURS)


def missing_hours(rows, claimed):
    """首末记录之间既未入表也未被在途补录单占用的整点。"""
    present = {row["hour"] for row in rows}
    if not present:
        return []
    cursor = min(present)
    last = max(present)
    missing = []
    while cursor <= last:
        if cursor not in present and cursor not in claimed:
            missing.append(cursor)
        cursor += timedelta(hours=1)
    return missing


def segments(hours):
    """连续的缺抄整点归并为一段。"""
    runs = []
    for hour in sorted(hours):
        if runs and hour - runs[-1][-1] == timedelta(hours=1):
            runs[-1].append(hour)
        else:
            runs.append([hour])
    return runs


def complete_runs(rows):
    """已入表记录按整点连续性分组，作为可重演的完整旧记录。"""
    runs = []
    for row in sorted(rows, key=lambda row: row["hour"]):
        if runs and row["hour"] - runs[-1][-1]["hour"] == timedelta(hours=1):
            runs[-1].append(row)
        else:
            runs.append([row])
    return runs


def impute(values, hours, gap_start, length):
    """按同钟点历史均值补值；无同钟点样本时退为此前全部记录均值。"""
    filled = list(values)
    history = values[:gap_start]
    for offset in range(length):
        clock = hours[gap_start + offset].astimezone(STATION).hour
        same = [value for value, at in zip(history, hours[:gap_start])
                if at.astimezone(STATION).hour == clock]
        filled[gap_start + offset] = mean(same) if same else mean(history)
    return filled


def deviation(rows, starts, length):
    """重演同钟点同长度断档：补值前后两次次日预测的逐时平均绝对偏差。"""
    clock = starts.astimezone(STATION).hour
    samples = []
    for run in complete_runs(rows):
        for index in range(len(run) - length + 1):
            if run[index]["hour"].astimezone(STATION).hour != clock:
                continue
            start = max(0, index + length - MAX_READINGS)
            if index - start < MIN_READINGS:
                continue
            window = run[start:index + length]
            values = [row["headroom_lpm"] for row in window]
            hours = [row["hour"] for row in window]
            patched = impute(values, hours, index - start, length)
            complete, _ = fit(values)
            estimate, _ = fit(patched)
            samples.append(mean(abs(a - b) for a, b in zip(estimate, complete)))
    return round(mean(samples), 2) if samples else None


def ranked_segments(rows, claimed):
    """待派断档按预测影响排序：平均偏差大的先派，没样本的按最早先补。"""
    board = []
    for run in segments(missing_hours(rows, claimed)):
        board.append({
            "starts": run[0],
            "hours": run,
            "length": len(run),
            "priority": deviation(rows, run[0], len(run)),
        })
    board.sort(key=lambda seg: (
        seg["priority"] is None,
        -(seg["priority"] or 0),
        seg["starts"],
    ))
    return board


def sweep_expired(db, now):
    """过期只退回还缺的整点；已补的整点留在原单上，原单仍算过期。"""
    db.execute(
        """UPDATE backfill_hours SET returned_at = %s
           WHERE filled_at IS NULL AND returned_at IS NULL
             AND order_code IN (SELECT code FROM backfill_orders
                                WHERE state = %s AND expires_at <= %s)""",
        (now, BackfillState.OPEN, now),
    )
    db.execute(
        "UPDATE backfill_orders SET state = %s WHERE state = %s AND expires_at <= %s",
        (BackfillState.EXPIRED, BackfillState.OPEN, now),
    )


def live_hours(db):
    return {row["hour"] for row in db.all(
        "SELECT hour FROM backfill_hours WHERE filled_at IS NULL AND returned_at IS NULL")}


def detail(db, code):
    order = db.one("SELECT * FROM backfill_orders WHERE code = %s", (code,))
    if not order:
        raise HTTPException(404, "补录单不存在")
    order["hours"] = db.all(
        """SELECT hour, filled_at, returned_at FROM backfill_hours
           WHERE order_code = %s ORDER BY hour""",
        (code,),
    )
    return order


def board(db):
    now = datetime.now(timezone.utc)
    sweep_expired(db, now)
    orders = db.all(
        "SELECT * FROM backfill_orders ORDER BY claimed_at DESC, code DESC LIMIT 20")
    for order in orders:
        order["hours"] = db.all(
            """SELECT hour, filled_at, returned_at FROM backfill_hours
               WHERE order_code = %s ORDER BY hour""",
            (order["code"],),
        )
    return {
        "now": now,
        "segments": ranked_segments(readings(db), live_hours(db)),
        "orders": orders,
    }


def next_code(db, now):
    prefix = "BF-" + now.astimezone(STATION).strftime("%Y%m%d") + "-"
    last = db.one(
        "SELECT code FROM backfill_orders WHERE code LIKE %s ORDER BY code DESC LIMIT 1",
        (prefix + "%",),
    )
    sequence = int(last["code"].rsplit("-", 1)[1]) + 1 if last else 1
    return prefix + f"{sequence:02d}"


def claim(db, email):
    """领单：一班最多一段在手，重试返回原单，同一整点只派给一班。"""
    now = datetime.now(timezone.utc)
    control(db, lock=True)
    sweep_expired(db, now)
    existing = db.one(
        "SELECT code FROM backfill_orders WHERE shift = %s AND state = %s",
        (email, BackfillState.OPEN),
    )
    if existing:
        return {"order": detail(db, existing["code"]), "fresh": False}
    queue = ranked_segments(readings(db), live_hours(db))
    if not queue:
        raise HTTPException(409, "当前没有待派的断档，新断档会在交班核对后出现")
    segment = queue[0]
    code = next_code(db, now)
    db.execute(
        """INSERT INTO backfill_orders(code, shift, priority, expires_at)
           VALUES (%s, %s, %s, %s)""",
        (code, email, segment["priority"], now + ORDER_TTL),
    )
    for hour in segment["hours"]:
        db.execute(
            "INSERT INTO backfill_hours(order_code, hour) VALUES (%s, %s)",
            (code, hour),
        )
    return {"order": detail(db, code), "fresh": True}


def credit_reading(db, hour):
    """直接补录也算到领单：入表整点记到当前在途单。

    旧班迟到的记录照样入表；整点已转派的记到新单，旧单仍算过期。
    单上的整点补齐才结案。
    """
    now = datetime.now(timezone.utc)
    sweep_expired(db, now)
    live = db.one(
        """SELECT h.order_code FROM backfill_hours h
           JOIN backfill_orders o ON o.code = h.order_code
           WHERE h.hour = %s AND h.filled_at IS NULL AND h.returned_at IS NULL
             AND o.state = %s""",
        (hour, BackfillState.OPEN),
    )
    if not live:
        return None
    db.execute(
        "UPDATE backfill_hours SET filled_at = %s WHERE order_code = %s AND hour = %s",
        (now, live["order_code"], hour),
    )
    remaining = db.one(
        """SELECT COUNT(*) AS n FROM backfill_hours
           WHERE order_code = %s AND filled_at IS NULL AND returned_at IS NULL""",
        (live["order_code"],),
    )["n"]
    if not remaining:
        db.execute(
            "UPDATE backfill_orders SET state = %s, closed_at = %s WHERE code = %s",
            (BackfillState.CLOSED, now, live["order_code"]),
        )
    return live["order_code"]
