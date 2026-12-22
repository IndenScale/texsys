import { s, fmt, get, options, type Row } from "./base";
import type { ViewState } from "./render";

type Series = { label: string; tone: string; xy: number[][] };
function lineChart(series: Series[], xLabel: string, yLabel: string, x: number, limit?: number) {
  const points = series.flatMap((r) => r.xy);
  const end = Math.max(...points.map((p) => p[0]));
  const low = Math.floor(Math.min(...points.map((p) => p[1])) * 10) / 10;
  const high = Math.ceil(Math.max(...points.map((p) => p[1]), limit ?? 0) * 10) / 10;
  const span = Math.max(0.01, high - low);
  const xp = (a: number) => 50 + (448 * a) / end,
    yp = (a: number) => 162 - (132 * (a - low)) / span;
  const axis = [0, 0.25, 0.5, 0.75, 1]
    .map((u) => {
      const y = low + u * span,
        t = u * end;
      return `<path d="M50 ${yp(y)}H498" stroke="var(--rule)"/><text text-anchor="end" x="40" y="${yp(y) + 4}">${fmt(y, 2)}</text>
  <text text-anchor="middle" x="${xp(t)}" y="183">${fmt(t)}</text>`;
    })
    .join("");
  const lines = series
    .map(
      (r) =>
        `<polyline fill="none" stroke="${r.tone}" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4" points="${r.xy.map((p) => xp(p[0]) + "," + yp(p[1])).join(" ")}"/>`,
    )
    .join("");
  const border =
    limit === undefined
      ? ""
      : `<path d="M50 ${yp(limit)}H498" stroke="var(--hot)" stroke-width="1.6" stroke-dasharray="5 3"/>`;
  const guide = `<path class="locator" d="M0 25V163" stroke="var(--dim)" stroke-width="2" transform="translate(${xp(x)},0)"/>`;
  return `<svg viewBox="0 0 532 209" class="series" role="img" aria-label="${s(yLabel)}随${s(xLabel)}的变化">
 <g fill="var(--muted)" font-size="13" font-family="inherit"><text x="12" y="15">${s(yLabel)}</text>${axis}${border}${guide}${lines}<text x="274" y="204" text-anchor="middle">${s(xLabel)}</text></g></svg>
 <div class="legends">${series.map((r) => `<span><i class="dot" style="background:${r.tone}"></i>${s(r.label)}</span>`).join("")}
 ${limit !== undefined ? `<span><i class="dot warm"></i>上限 ${fmt(limit)} °C</span>` : ""}</div>`;
}
function move(root: HTMLElement, f: number) {
  get(".locator", root).setAttribute("transform", "translate(" + (50 + 448 * f) + ",0)");
}
export function probe(
  host: HTMLElement,
  m: Row,
  view: ViewState,
  mode: string,
  update: () => void,
  choose: (condition: string) => void,
) {
  let frame = 0;
  const key = m.keyData;
  const item = key?.[view.selected];
  const id = item ? view.selected : key ? Object.keys(key)[0] : mode;
  const cooler = key ? null : m.conditions[id];
  const limit = m.checks.find((q: Row) => q.rule === "A-PEAK" && q.case === id)?.limit;
  const transient = cooler?.transient;
  const title = key ? "按压与回程" : "失电与供液恢复";
  const header = `<div class="panel-header"><div><span class="kicker">${key ? "标称力程模型" : "集总热模型"}</span><h2>${title}</h2></div>${key ? "" : `<label class="filter"><select id="event" aria-label="切换工况">${options(Object.fromEntries(Object.keys(m.conditions).map((k) => [k, "工况 " + k])), mode)}</select><span class="icon">▾</span></label>`}</div>`;
  const operation = cooler
    ? `<p class="trace-note">${s(cooler.condition.rail)} · ${s(cooler.condition.cdu)} · 冷源 ${fmt(cooler.condition.restart_s)} s 后重启，${fmt(cooler.condition.ramp_s)} s 爬坡</p>`
    : "";
  const listen = () => {
    const event = get<HTMLSelectElement>("#event", host);
    if (event) event.onchange = () => choose(event.value);
  };
  const stop = () => {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    const b = get("#animate", host);
    if (b) b.textContent = "播放";
  };
  if (!key && !transient) {
    const reason = m.checks.find((x: Row) => x.case === id && x.rule === "A-PEAK")?.reason;
    host.innerHTML =
      header +
      operation +
      `<div class="notice"><b>混合出口温度无法判定</b><p>${s(reason)}。工况 ${s(id)} 没有可回放的温度序列。</p></div>`;
    listen();
    return stop;
  }
  if (key && !item) {
    host.innerHTML =
      header +
      `<p>选择一个键位查看弹簧的名义力程和按压动作。</p><button class="button" data-key-id="${s(id)}">定位 ${s(key[id].name)} 键</button>`;
    return stop;
  }
  const rows: number[][] = transient?.series ?? [];
  const curves: Series[] = key
    ? [
        { label: "下压", tone: "var(--teal)", xy: item.spring.map((r: Row) => [r.z_mm, r.down_N]) },
        { label: "回程", tone: "var(--blue)", xy: item.spring.map((r: Row) => [r.z_mm, r.up_N]) },
      ]
    : [{ label: "混合出口", tone: "var(--teal)", xy: rows.map((q) => q.slice(0, 2)) }];
  const n = key ? 100 : rows.length - 1;
  const start = key ? view.press : 0;
  const xEnd = key ? item.travel_mm : rows[n][0];
  const label = key ? "键帽下移量" : "回放时刻";
  const plot = lineChart(
    curves,
    key ? "位移 / mm" : "时间 / s",
    key ? "力 / N" : "温度 / °C",
    key ? (start * xEnd) / 100 : 0,
    key ? undefined : limit,
  );
  const note = key
    ? `${s(item.name)} 键 · 触发 ${fmt(item.make_mm)} mm · 复位 ${fmt(item.reset_mm)} mm。按标称行程移动键帽，力程取自设计输入。`
    : `峰值 ${fmt(transient.peak_c, 3)} °C 出现在 ${fmt(transient.peak_s, 3)} s。回放按求解器采样时刻推进。`;
  host.innerHTML =
    header +
    operation +
    plot +
    `<div class="readout"><output id="position"></output><button class="button" id="animate">播放</button></div>
 <label class="scrub"><span class="vh">${label}</span><input aria-label="${label}" type="range" min="0" max="${n}" value="${start}" id="time"></label>
 <p class="caption">${note}</p>`;
  listen();
  const stamp = get("#position", host);
  const bar = get<HTMLInputElement>("#time", host);
  const set = (i: number) => {
    bar.value = String(i);
    if (key) {
      view.press = i;
      const x = (xEnd * i) / 100;
      stamp.textContent = item.name + " · " + fmt(x, 3) + " / " + fmt(xEnd) + " mm";
      move(host, i / 100);
      update();
    } else {
      const [t, temp] = rows[i];
      stamp.textContent = fmt(t, 3) + " s   ·   " + fmt(temp, 3) + " °C";
      move(host, t / xEnd);
    }
    bar.setAttribute("aria-valuetext", stamp.textContent);
  };
  set(start);
  bar.oninput = () => {
    stop();
    set(Number(bar.value));
  };
  const play = get("#animate", host);
  play.onclick = () => {
    if (frame) {
      stop();
      return;
    }
    const origin = performance.now();
    const initial = Number(bar.value);
    const fraction = key ? initial / 200 : initial === n ? 0 : rows[initial][0] / xEnd;
    play.textContent = "暂停";
    const tick = (time: number) => {
      if (!host.isConnected || document.hidden) {
        stop();
        return;
      }
      const u = Math.min(1, Math.max(0, time - origin) / (key ? 3000 : 10000) + fraction);
      if (key) set(Math.round(100 * (1 - Math.abs(2 * u - 1))));
      else {
        const later = rows.findIndex((r) => r[0] > xEnd * u);
        set(later < 0 ? n : Math.max(0, later - 1));
      }
      if (u >= 1) {
        stop();
        return;
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
  };
  return stop;
}
