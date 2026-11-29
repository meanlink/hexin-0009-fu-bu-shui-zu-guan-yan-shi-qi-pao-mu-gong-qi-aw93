import { esc } from "../ui.js";
import { day, hour } from "./clock.js";

export function sensorStrip(readings) {
  const last = readings.slice(-48);
  if (!last.length) return '<p class="empty">请补齐两天整点读数以拟合首个时序模型。</p>';
  const max = Math.max(1, ...last.map(row => row.headroom_lpm));
  const cells = [];
  last.forEach((row, index) => {
    if (index) {
      const missed = Math.round((new Date(row.hour) - new Date(last[index - 1].hour)) / 36e5) - 1;
      for (let gap = 1; gap <= missed; gap += 1) {
        const at = new Date(new Date(last[index - 1].hour).getTime() + gap * 36e5);
        cells.push(`<div class="is-gap" title="${esc(day(at))} ${hour(at)} · 漏抄待补"><i style="--level:6%"></i></div>`);
      }
    }
    cells.push(`<div title="${esc(day(row.hour))} ${hour(row.hour)} ·
         ${row.headroom_lpm} L/min · ${row.gauge_kpa} kPa"><i style="--level:${(100 * row.headroom_lpm / max).toFixed(2)}%"></i></div>`);
  });
  return `<figure class="sensor-strip">
    <figcaption>最近 ${last.length} 条记录 ｜ ${day(last[0].hour)} 至 ${day(last.at(-1).hour)}</figcaption>
    <div class="sensor-columns">${cells.join("")}</div>
    <small>柱高使用近 48 条记录内的最大余量作比例。斜纹柱为漏抄整点，可在下方派单补录。压力和流量是分别记录的整点读数。</small>
  </figure>`;
}
