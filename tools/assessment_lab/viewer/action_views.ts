/** Diagrams are projections of recorded assignments, contact traces and three-view distances. */
import { s, fmt, type Row } from "./base";
export const states = ["正常运行", "A 区退出", "B 区退出", "C 区退出"];
export const service = ["AB", "BC", "CA"];
export const scale = (value: number) => fmt(value / 30000, 4);
const ink = (name: string) => "var(--" + name + ")";
const letter = (id: number) => "ABC"[id];
const segment = (title: string, data: string) =>
  `<div><dt>${s(title)}</dt><dd>${s(data)}</dd></div>`;
function drawBox(
  x: number,
  y: number,
  width: number,
  heading: string,
  value: string,
  level: "inactive" | "bad" | "ok" | "zone",
) {
  const fill = { inactive: "haze", bad: "rose", ok: "pale", zone: "bluewash" }[level];
  const edge = { inactive: "dim", bad: "red", ok: "teal", zone: "blue" }[level];
  return `<g transform="translate(${x} ${y})"><rect width="${width}" height="76" rx="10" fill="${ink(fill)}" stroke="${ink(edge)}" stroke-width="1.4" ${level === "inactive" ? 'stroke-dasharray="5 4"' : ""}/>
  <text x="15" y="26" fill="${ink(level === "inactive" ? "muted" : edge)}" font-size="15" font-weight="600">${s(heading)}</text>
  <text x="15" y="55" fill="${ink("ink")}" font-size="18" font-weight="650">${s(value)}</text></g>`;
}
export function powerDiagram(item: Row, option: Row, state: number) {
  const data = option.view,
    v = data.states[state],
    plan = option.design.plan;
  const recipe = item.profile.recipe,
    point = recipe.observed.coolers[plan[0] - 1];
  const rows = ["A", "B", "C"];
  const used: number[] = v.used;
  const total = data.groups.reduce((sum: number, x: number) => sum + x, 0) + 30 * data.pump_w;
  const names = [...service, "泵组"];
  const figures: number[][] = [...v.loads, rows.map((_, j) => (j === v.zone ? v.draw : 0))];
  const gaps: number[] = [...v.missing, data.pump_w * 30 - v.draw];
  const demands: number[] = [...data.groups, data.pump_w * 30];
  const left = (i: number) => 60 + 130 * i;
  const right = (i: number) => 16 + 98 * i;
  const legs: string[] = [];
  const tables: string[] = [];
  for (const [idx, group] of figures.entries()) {
    for (const [j, draw] of group.entries()) {
      if (draw <= 0) continue;
      const top = left(j) + 36 + (idx - 1) * 7;
      const bottom = right(idx) + 38 + (j - 1) * 8;
      const title = `${rows[j]} 区供给 ${names[idx]} · ${scale(draw)} kW`;
      legs.push(
        `<path d="M214 ${top} C340 ${top} 379 ${bottom} 505 ${bottom}" stroke="${ink(idx === 3 ? "hot" : j === 1 ? "teal" : "blue")}" stroke-opacity=".78" fill="none" stroke-width="${idx === 3 ? 3 : Math.max(2, (40 * draw) / total)}" ${idx === 3 ? 'stroke-dasharray="7 4"' : ""}><title>${s(title)}</title></path>`,
      );
    }
    tables.push(
      `<tr><th scope="row">${names[idx]}</th>${group.map((n) => `<td>${scale(n)}</td>`).join("")}<td class="${gaps[idx] ? "a-fail" : ""}">${scale(gaps[idx])}</td></tr>`,
    );
  }
  const supply = rows
    .map((r, j) => {
      const down = j === state - 1;
      const count = data.components[j].number;
      return drawBox(
        2,
        left(j),
        212,
        down ? `${r} 区已退出` : `${r} 区 · ${count} 台 UPS`,
        down ? "停止供电" : `${scale(used[j])} kW`,
        down ? "inactive" : "zone",
      );
    })
    .join("");
  const loads = names
    .map((r, i) =>
      drawBox(
        505,
        right(i),
        211,
        i === 3 ? `水泵 · ${letter(v.zone)} 区供电` : `IT 负荷 · ${r}`,
        gaps[i] ? `缺 ${scale(gaps[i])} kW` : `${scale(demands[i])} kW`,
        gaps[i] ? "bad" : "ok",
      ),
    )
    .join("");
  const gap = `${states[state]}，${v.deficit ? `缺供 ${scale(v.deficit)} kW` : "负荷全部满足"}`;
  return `<div class="a-glance" aria-live="polite"><strong class="${v.deficit ? "a-fail" : "a-good"}" data-deficit="${v.deficit}">${s(gap)}</strong><span>虚线支路为不可拆分的泵组</span></div>
    <div class="a-figure" tabindex="0" role="region" aria-label="分区负荷图">
    <svg class="a-flow" viewBox="0 0 720 404" role="img" aria-label="${s(gap)}。左侧为各区实际输出，右侧为需求或缺供。详见分配表。">${legs.join("")}${supply}${loads}</svg></div>
    <dl class="a-summary">
     ${segment("冷机", `第 ${point[0]} 型 · ${point[1]} 用 ${point[2]} 备`)}
     ${segment("水泵输入", fmt(point[3] / 1000, 3) + " kW")}
     ${segment("泵组可选供区", service[plan[1] - 1])}
     ${segment("供电柜总质量", fmt(data.components.reduce((sum: number, z: Row) => sum + z.number * z.grams, 0) / 1000) + " kg")}
    </dl>
    <details class="a-details"><summary>查看逐区功率与设备</summary>
     <div class="scroll" tabindex="0" aria-label="分区供电分配" role="region"><table><caption>${states[state]} · kW</caption><thead><tr><th>需求</th><th>A 供给</th><th>B 供给</th><th>C 供给</th><th>缺供</th></tr></thead><tbody>${tables.join("")}
      <tr><th scope="row">可用上限</th>${rows.map((_, i) => `<td>${i === state - 1 ? "0" : scale(data.capacity[i])}</td>`).join("")}<td>—</td></tr></tbody></table></div>
     <p>${data.components.map((z: Row, i: number) => `${rows[i]} 区 ${z.number} × ${fmt(z.va / 1000)} kVA`).join("　")}。可用功率取额定有功与额定视在功率 × 0.95 的较小值。表中功率按实际路由显示，负荷按 1/30 W 计算。</p></details>`;
}

export function plateDiagram(item: Row, option: Row, show: boolean) {
  const [q, , , a, b] = option.design.plan,
    data = option.view;
  const path =
    item.outline.path
      .map((p: number[], i: number) => (i ? "L" : "M") + p[0] / 1e6 + " " + p[1] / 1e6)
      .join("") + "Z";
  const [w, h] = item.profile.recipe.observed.frame.map((c: number) => c * 5);
  const edge = 7.05;
  const frame = (center: number[], angle: number, palette: string, second: boolean) =>
    `<g transform="translate(${center[0] / 2000} ${center[1] / 2000}) rotate(${angle * 90})">
      ${show ? `<rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" stroke="${ink("dim")}" fill="none" vector-effect="non-scaling-stroke" stroke-dasharray="4 4"/>` : ""}
      <path d="${path}" vector-effect="non-scaling-stroke" stroke="${ink(palette)}" stroke-width="1.8" fill="${ink(palette)}" fill-opacity=".17" ${second ? 'stroke-dasharray="6 2"' : ""}/></g>`;
  const issues = option.decision.checks
    .filter((v: Row) => v.status !== "pass")
    .map((v: Row) => v.rule);
  const caption = issues.includes("interpart")
    ? "区域重叠或间距不足"
    : issues.length
      ? "板材边界不足"
      : "板件净距与边界符合要求";
  const dims = `${a} × ${b} mm`;
  return `<div class="a-glance"><strong class="${issues.length ? "a-fail" : "a-good"}">${caption}</strong><span>母板 ${dims}</span></div>
 <div class="a-figure a-fit"><svg class="a-panel" viewBox="${-edge * 2} ${-edge * 2} ${a + 4 * edge} ${b + 4 * edge}" role="img" aria-label="两件外轮廓排料，${caption}。第二件逆时针转 ${90 * q} 度">
   <rect width="${a}" height="${b}" fill="${ink("white")}" stroke="${ink("muted")}" vector-effect="non-scaling-stroke"/>
   <rect x="${edge}" y="${edge}" width="${a - 2 * edge}" height="${b - 2 * edge}" stroke="${ink(issues.some((n: string) => n.startsWith("combined")) ? "red" : "dim")}" stroke-width="1.3" fill="${ink("haze")}" stroke-dasharray="5 3" vector-effect="non-scaling-stroke"/>
   <g transform="translate(0 ${b}) scale(1 -1)">${frame(data.first, 0, "teal", false)}${frame(data.second, q, issues.includes("interpart") ? "red" : "blue", true)}</g>
 </svg></div>
 <div class="a-legend"><span><i class="a-fixed"></i>第一件</span><span><i class="a-moved"></i>第二件 · ${q * 90}°</span><span>内框 · 每侧 7.05 mm</span></div>
 <dl class="a-summary">
 ${segment("三视图最小净距", fmt(data.gap_nm / 1e6, 6) + " mm")}
 ${segment("板边几何最小值", fmt(data.edge_nm / 1e6, 6) + " mm")}
 ${segment("X 方向合计余量", fmt(data.combined_um[0] / 1000, 3) + " mm")}
 ${segment("Y 方向合计余量", fmt(data.combined_um[1] / 1000, 3) + " mm")}
 </dl><p class="a-caption">显示 KiCad 外轮廓。净距取三份投影两两组合的最小值。裁决还使用保守排除区，外框由实际包络居中。</p>`;
}

export const address = (key: number[]) => `R${key[0]} · C${key[1]}`;
export function keyDiagram(item: Row, option: Row, layout: number, step: number, keyIndex: number) {
  const obs = item.profile.recipe.observed;
  const keys: number[][] = obs.variants[layout],
    layer = option.view.layouts[layout];
  const program = layer.program,
    current = program[step],
    type = current[0];
  const lit = type === "change" ? [] : type === "single" ? [current[1]] : [current[1], current[2]];
  const missed: number[][] = layer.missed;
  const wrong = missed.flat();
  const selected = keys[keyIndex];
  const bound = (axis: number) => Math.max(...keys.map((k) => k[2 + axis] + k[4 + axis] / 2));
  const w = bound(0),
    h = bound(1),
    scale = obs.ticks_per_u;
  const inset = scale / 8;
  const shown = (n: number) => fmt(n / scale, 4);
  const top =
    type === "change"
      ? `切到第 ${current[1] + 1} 挡`
      : lit.map((n) => address(keys[n])).join(" ＋ ");
  const dots = keys
    .map(([r, c, x, y, a, b], i) => {
      const border = wrong.includes(i),
        on = lit.includes(i),
        focus = keyIndex === i;
      const color = border ? "red" : on ? "teal" : focus ? "focus" : "muted";
      const fill = on ? (border ? "rose" : "pale") : border ? "rose" : focus ? "bluewash" : "white";
      const size = Math.min(scale * 0.255, a * 0.32, b * 0.55);
      return `<g data-position="${i}" transform="translate(${x} ${y})" class="a-key">
   <title>${i + 1} · R${r} C${c} · ${shown(a)} × ${shown(b)} U</title>
   <rect x="${-a / 2 + 0.22 * inset}" y="${-b / 2 + 0.22 * inset}" rx="${0.9 * inset}" width="${a - 0.44 * inset}" height="${b - 0.44 * inset}" fill="${ink(fill)}" stroke="${ink(color)}" vector-effect="non-scaling-stroke" stroke-width="${focus || on ? 2.3 : border ? 1.8 : 0.65}"/>
   ${focus ? `<rect x="${-a / 2 + 0.6 * inset}" y="${-b / 2 + 0.6 * inset}" width="${a - 1.2 * inset}" height="${b - 1.2 * inset}" rx="${0.5 * inset}" stroke="${ink("focus")}" vector-effect="non-scaling-stroke" stroke-dasharray="2 2" fill="none"/>` : ""}
   <text fill="${ink(color)}" font-weight="${focus || border || on ? 700 : 500}" text-anchor="middle" font-size="${size}" y="${size * 0.35}">${i + 1}</text>
   ${on ? `<circle r="${0.48 * inset}" cx="0" cy="${b / 2 - 1.2 * inset}" fill="${ink(color)}"/>` : ""}</g>`;
    })
    .join("");
  const beam =
    lit.length === 2
      ? `<line x1="${keys[lit[0]][2]}" y1="${keys[lit[0]][3]}" x2="${keys[lit[1]][2]}" y2="${keys[lit[1]][3]}" stroke="${ink("teal")}" stroke-width="1.5" stroke-dasharray="6 4" vector-effect="non-scaling-stroke"/>`
      : "";
  const hits = program.flatMap((p: any[], i: number) =>
    p[0] !== "change" && (p[1] === keyIndex || (p[0] === "pair" && p[2] === keyIndex))
      ? [i + 1]
      : [],
  );
  const check = missed.length
    ? `互换不能区分 · ${missed.map(([a, b]) => `${a + 1} 和 ${b + 1} 号键`).join("、")}`
    : "可识别全部规定故障";
  return `<div class="a-glance"><strong class="${missed.length ? "a-fail" : "a-good"}">布局 ${layout + 1} · ${check}</strong><span>${keys.length} 键 · ${layer.strokes} 次按压 · ${layer.changes} 次换挡</span></div>
 <div class="a-figure" role="region" tabindex="0" aria-label="按键位置与检测动作">
 <svg class="a-keyplane" style="min-width:${Math.max(300, Math.round((w / scale) * 37))}px" viewBox="${-inset} ${-inset} ${w + 2 * inset} ${h + 2 * inset}" role="img" aria-label="${s(check)}。当前第 ${step + 1} 步，${s(top)}">${dots}${beam}</svg></div>
 <div class="a-legend"><span><i class="a-fixed"></i>当前按下</span><span><i class="a-focus"></i>选定键</span>${missed.length ? '<span class="a-fail">红框 · 互换漏检</span>' : ""}<span>序号按矩阵地址排列</span></div>
 <div class="a-now"><strong>${step + 1} / ${program.length} · ${type === "pair" ? "双键" : type === "single" ? "单键" : "换挡"}</strong> <span>${s(top)}</span></div>
 <dl class="a-summary">${segment(`${keyIndex + 1} 号键 · 逻辑地址`, address(selected))}${segment("触发步骤", hits.join("、"))}
 ${segment("中心位置", shown(selected[2]) + " × " + shown(selected[3]) + " U")}${segment("键位跨度", shown(selected[4]) + " × " + shown(selected[5]) + " U")}</dl>
 <p class="a-caption">已注入 ${fmt(layer.faults.opens)} 组断路与 ${fmt(layer.faults.transpositions)} 组双键互换。检测上限 ${layer.limit} 周期，实际 ${program.length} 周期。</p>`;
}

/** Only scroll the board viewport. Keep the page and the keyboard focus in place. */
export function followContact(
  root: HTMLElement,
  action: Array<number | string>,
  selected?: number,
) {
  const box = root.querySelector<HTMLElement>(".a-figure");
  if (!box || box.scrollWidth <= box.clientWidth) return;
  const ids =
    selected != null
      ? [selected]
      : action[0] === "pair"
        ? action.slice(1, 3)
        : action[0] === "single"
          ? action.slice(1, 2)
          : [];
  const region = box.getBoundingClientRect();
  const points = ids.map((i) =>
    box.querySelector('[data-position="' + i + '"]')!.getBoundingClientRect(),
  );
  if (!points.length) return;
  let lo = Math.min(...points.map((p) => p.left)) - 6,
    hi = Math.max(...points.map((p) => p.right)) + 6;
  if (hi - lo > region.width) {
    lo = points[0].left - 6;
    hi = points[0].right + 6;
  }
  if (lo < region.left) box.scrollLeft -= region.left - lo;
  else if (hi > region.right) box.scrollLeft += hi - region.right;
}
