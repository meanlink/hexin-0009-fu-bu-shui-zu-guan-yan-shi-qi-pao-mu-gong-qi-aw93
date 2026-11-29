import { esc, table, tag } from "../ui.js";
import { identity } from "../session.js";
import { day, hour } from "./clock.js";
import { backfillNames } from "./labels.js";

const tones = {open: "", closed: "ok", expired: "warn"};

function chips(order) {
  return order.hours.map(slot => {
    const state = slot.filled_at ? "done" : slot.returned_at ? "returned" : "wait";
    const mark = slot.filled_at ? " ✓" : slot.returned_at ? " ↩" : "";
    return `<span class="fill-chip ${state}">${hour(slot.hour)}${mark}</span>`;
  }).join("");
}

function myOrder(order) {
  const done = order.hours.filter(slot => slot.filled_at).length;
  return `<div class="my-backfill">
    <strong>${esc(order.code)} · ${backfillNames[order.state]}</strong>
    <span>${day(order.hours[0].hour)} ${hour(order.hours[0].hour)} 起 ${order.hours.length} 个整点
      ｜ 已补 ${done}/${order.hours.length} ｜ ${day(order.expires_at)} ${hour(order.expires_at)} 前有效</span>
    <div class="fill-chips">${chips(order)}</div>
    <span>用右侧补录表逐点记入即计入本单；补齐后自动结案，过期只退回还缺的整点。</span>
  </div>`;
}

export function backfillPanel(board, writable) {
  const me = identity()?.email;
  const mine = board.orders.find(order => order.state === "open" && order.shift === me);
  const queue = board.segments.map((seg, index) => [
    index + 1,
    day(seg.starts) + " " + hour(seg.starts),
    seg.length + " 小时",
    seg.priority == null ? "无样本·按最早" : `偏差 ${seg.priority} L/min`,
  ]);
  const orders = board.orders.map(order => {
    const done = order.hours.filter(slot => slot.filled_at).length;
    const last = order.state === "open" ? hour(order.expires_at) + " 截止"
      : order.state === "closed" ? hour(order.closed_at) + " 结案" : "还缺整点已退回";
    return [
      order.code,
      order.shift,
      {html: tag(backfillNames[order.state], tones[order.state])},
      `${done}/${order.hours.length}`,
      day(order.claimed_at) + " " + hour(order.claimed_at),
      last,
    ];
  });
  return `<h2>断档补录派单</h2>
    <p class="backfill-hint">按预测影响派单：重演同钟点同长度断档，补值后的次日预测平均偏差大的先派；没样本的段先补早的。一班最多领一段。</p>
    ${mine ? myOrder(mine) : ""}
    ${queue.length ? table(["顺位", "起始整点", "长度", "预测影响"], queue) : '<p class="empty">当前没有待派的断档。</p>'}
    ${writable && queue.length && !mine ? '<button data-claim>领取最高优先级段</button>' : ""}
    ${orders.length ? "<h3>补录单记录</h3>" + table(["单号", "班次", "状态", "进度", "领取", "截止/结案"], orders) : ""}`;
}
