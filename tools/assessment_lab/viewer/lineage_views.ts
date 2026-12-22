/** Read-only projections. A view never calculates a verdict or restores a missing score. */
import { fmt, s, type Row, toggles, attach, get, options, all, statusName, icon } from "./base";
import { followContact, keyDiagram, powerDiagram, states, address } from "./action_views";

const roles: Record<string, string> = {
  reference: "最优方案",
  alternative: "另一合格方案",
  alias: "互换漏检",
  deficit: "减少端口",
  skip_healthy: "转供不足",
  reduced: "少一台 UPS",
  overbook: "台数越界",
  nominal: "仅满足正常工况",
  outage: "备用不足",
};
const labels: Record<string, string> = {
  declared: "检测周期",
  joint: "联动成本指数",
  planes: "端口预留指数",
  central: "设备成本指数",
  dualfeed: "UPS 总质量",
  cabinet: "机柜数",
};
const bounds: Record<string, string> = {
  declared: "按固件声明的位置和理想触点检查断路、地址互换和检测周期。暂未验证实板位置与探针公差。",
  joint: "按静态负载检查泵组和双路供电的联合切换。切换瞬态与现场接线需另行核验。",
  planes: "A、B 两侧分别预留带宽。对侧退出后，本侧再失去任一已分配的整组端口。只核对本地预留。",
  central: "把指定 IT 情景作为热负荷，比较稳态与单支路设备退出后的供冷和排热条件。",
  dualfeed: "逐区退出后检查双路负荷能否转供。时延、电池与保护动作未建模。",
  cabinet: "每柜按声明上限减去末位半步。两类预留同时取峰值，失去任意一整柜后检查剩余数量。",
};
const parts: Record<string, string> = {
  normal: "正常",
  drop_liquid: "液冷退出一列",
  drop_air: "风冷退出一列",
  air: "风冷",
  liquid: "液冷",
  online: "运行列数",
  unloading: "卸载下限",
  steady: "稳态余量",
  return: "回水上限",
  motor: "电机余量",
  rejection: "排热上限",
  feed: "供电上限",
  split_range: "可分摊区间",
  feasible_transfer: "转供余量",
  ends: "端口数",
  nominal: "标称总带宽",
  unique_response: "可辨认的按键",
  cycle_budget: "检测周期",
};
function label(rule: string, kind: string) {
  return rule
    .split("/")
    .map(
      (k) =>
        parts[k] ||
        k
          .replace(/^condition_(\d+)$/, "工况 $1")
          .replace(/^loss_(\w+)$/, "$1 区退出")
          .replace(/^forced_(\w+)$/, "$1 区强制接入")
          .replace(/^inventory_(\d+)$/, "第 $1 类存量")
          .replace(/^after_loss_(\d+)$/, kind === "cabinet" ? "失去第 $1 种柜" : "失去第 $1 类一组")
          .replace(/^copies_(\d+)$/, "第 $1 种柜数量")
          .replace(/^outlets_(\d+)$/, "第 $1 种柜预留")
          .replace(/^peak_(\d+)$/, "第 $1 种柜峰值"),
    )
    .join(" · ");
}
const units: Record<string, string> = {
  blocks: "组",
  devices: "份",
  ends: "个",
  train: "列",
  cabinets: "柜",
};
const quantity = (n: number, u: string) =>
  u === "W/30" ? fmt(n / 30000, 5) + " kW" : fmt(n) + (u ? " " + s(units[u] || u) : "");
const cost = (n: number, k: string) => (k === "dualfeed" ? fmt(n / 1000, 3) + " kg" : fmt(n));
function checks(item: Row, outcome: Row) {
  const list: Row[] = outcome.decision.checks;
  const kind = item.scope;
  if (!list.length)
    return `<p class="l-failure">${outcome.decision.issue === "Unknown UPS rating or count" ? "UPS 型号或数量超出范围" : s(outcome.decision.issue)}</p>`;
  const active = list.filter((r) => r.status !== "pass");
  const display = [...active, ...list.filter((r) => r.status === "pass")];
  return `<details class="l-provenance l-checks"><summary>核对 ${list.length} 个判据${active.length ? " · " + active.length + " 项未通过" : ""}</summary>
 <div class="scroll" tabindex="0" role="region" aria-label="裁决读数与约束"><table><thead><tr><th>对象与判据</th><th>读数</th><th>要求</th><th>判定</th></tr></thead><tbody>${display
   .map((r) => {
     const requirement =
       r.required != null
         ? (r.rule === "cycle_budget" ? "≤ " : "= ") + fmt(r.required)
         : [
             r.minimum != null ? "≥ " + quantity(r.minimum, r.unit) : "",
             r.maximum != null ? "≤ " + quantity(r.maximum, r.unit) : "",
           ]
             .filter(Boolean)
             .join("，");
     return `<tr data-rule="${s(r.rule)}"><th scope="row">${r.objects ? "布局 " + (r.objects[0] + 1) + " · " : ""}${s(label(r.rule, kind))}</th>
 <td>${quantity(r.actual ?? r.value, r.unit)}</td><td>${requirement}</td><td class="${r.status === "pass" ? "a-good" : "a-fail"}">${statusName(r.status)}</td></tr>`;
   })
   .join("")}</tbody></table></div></details>`;
}

function choice(root: HTMLElement, name: string, value: string) {
  all("[data-" + name + "]", root).forEach((b) =>
    b.setAttribute("aria-pressed", String(b.getAttribute("data-" + name) === value)),
  );
}

function layout(root: HTMLElement, item: Row, move: Row) {
  let layout = Math.max(
      0,
      move.view.layouts.findIndex((v: Row) => v.missed.length),
    ),
    step = 0,
    selected = 0;
  const variants = item.profile.recipe.observed.variants as number[][][];
  root.innerHTML = `<div class="l-form"><label>布局<select id="l-variant">${variants.map((v, i) => `<option value="${i}" ${layout === i ? "selected" : ""}>${i + 1} · ${v.length} 键</option>`).join("")}</select></label>
 <label>选定键<select id="l-key"></select></label><div class="l-motion"><button id="l-back" class="square" aria-label="前一动作">${icon("left")}</button>
 <input id="l-step" min="0" type="range" aria-label="检测动作"><button id="l-forward" class="square" aria-label="后一动作">${icon("right")}</button></div></div>
 <div id="l-motion"></div>`;
  const variant = get<HTMLSelectElement>("#l-variant", root),
    key = get<HTMLSelectElement>("#l-key", root),
    seek = get<HTMLInputElement>("#l-step", root);
  const back = get<HTMLButtonElement>("#l-back", root),
    forward = get<HTMLButtonElement>("#l-forward", root);
  const scene = get("#l-motion", root);
  function draw(focusKey = false) {
    const max = move.view.layouts[layout].program.length - 1;
    step = Math.max(0, Math.min(step, max));
    key.value = String(selected);
    back.disabled = step === 0;
    forward.disabled = step === max;
    seek.max = String(max);
    seek.value = String(step);
    seek.setAttribute("aria-valuetext", `第 ${step + 1} 步，共 ${max + 1} 步`);
    const scroll = scene.querySelector(".a-figure")?.scrollLeft || 0;
    scene.innerHTML = keyDiagram(item, move, layout, step, selected);
    get(".a-figure", scene).scrollLeft = scroll;
    followContact(scene, move.view.layouts[layout].program[step], focusKey ? selected : undefined);
    attach(scene, "position", (v) => {
      selected = Number(v);
      draw(true);
    });
  }
  function reset() {
    key.innerHTML = options(
      Object.fromEntries(variants[layout].map((k, i) => [String(i), `${i + 1} · ${address(k)}`])),
      "0",
    );
    step = 0;
    selected = move.view.layouts[layout].missed[0]?.[0] ?? 0;
    draw(move.view.layouts[layout].missed.length > 0);
  }
  variant.onchange = () => {
    layout = Number(variant.value);
    reset();
  };
  key.onchange = () => {
    selected = Number(key.value);
    draw(true);
  };
  seek.oninput = () => {
    step = Number(seek.value);
    draw();
  };
  back.onclick = () => {
    step--;
    draw();
  };
  forward.onclick = () => {
    step++;
    draw();
  };
  reset();
}

function cabinets(el: HTMLElement, item: Row, move: Row) {
  const recipe = item.profile.recipe,
    obs = recipe.observed;
  const plan = move.design.plan;
  const tests = move.decision.checks as Row[];
  const read = (key: string) => tests.find((r) => r.rule === key)!;
  const duties = ["A", "B"];
  const patterns = [1, 2];
  const loss = tests.find((r) => r.status === "fail" && r.rule.includes("after_loss_"));
  const first = loss?.rule.at(-1) || "1";
  el.innerHTML = `<div class="l-labels"><h3>柜内配置</h3><span>每柜预算 ${fmt(obs.budget_w)} W</span></div>
 <div class="l-blueprints">${patterns
   .map((n) => {
     const [copies, a, b] = plan.slice((n - 1) * 3, n * 3);
     const peak = read("peak_" + n);
     return `<div><h4>配置 ${n} · ${copies} 柜</h4><div class="l-slots" role="img" aria-label="每柜 A 类 ${a} 份，B 类 ${b} 份">${Array.from({ length: recipe.study.outlets }, (_, j) => `<i class="${j < a ? "l-a" : j < a + b ? "l-b" : ""}"></i>`).join("")}</div>
 <span>A × ${a} B × ${b}</span><b data-watts="${peak.value}">${fmt(peak.value)} W</b></div>`;
   })
   .join(
     "",
   )}</div><p class="a-caption">每份预留功率 A ${fmt(obs.draw_w[0])} W B ${fmt(obs.draw_w[1])} W</p>
 ${toggles("loss", { "1": "配置 1 失一柜", "2": "配置 2 失一柜" }, first, "失柜工况")}<div id="l-survive" aria-live="polite"></div>`;
  function show(n: string) {
    choice(el, "loss", n);
    get("#l-survive", el).innerHTML = duties
      .map((role) => {
        const r = read(role + "/after_loss_" + n);
        return `<div data-survive="${role}"><span>${role} 类剩余</span><b class="${r.status === "pass" ? "a-good" : "a-fail"}">${r.value} 份</b><span>至少 ${r.minimum} 份</span></div>`;
      })
      .join("");
  }
  attach(el, "loss", show);
  show(first);
}

function planes(el: HTMLElement, item: Row, move: Row) {
  const obs = item.profile.recipe.observed;
  const checks: Row[] = move.decision.checks;
  const plan = move.design.plan;
  const strip = ["A", "B"]
    .map((name, j) => {
      const v = checks.find((r) => r.rule === name + "/nominal")!;
      const limits = checks
        .filter((r) => r.rule.startsWith(name + "/after_loss_"))
        .sort((a, b) => a.value - b.value);
      const worst = limits[0];
      return `<div><h4>平面 ${name}</h4><span>正常 <b class="${v.status === "pass" ? "a-good" : "a-fail"}">${v.value} Gb/s</b></span>
  <span>最少剩余 ${worst ? `<b class="${worst.status === "pass" ? "a-good" : "a-fail"}">${worst.value} Gb/s</b>` : "未分配"}</span>
  <div class="l-cables" aria-hidden="true">${obs.classes.flatMap(([rates]: [number[]], i: number) => Array.from({ length: plan[2 * i + j] }, () => `<i class="${worst?.rule === name + "/after_loss_" + (i + 1) ? "l-worst" : ""}">${rates.map((v) => `<span>${v}</span>`).join("")}</i>`)).join("")}</div></div>`;
    })
    .join("");
  el.innerHTML = `<div class="l-blueprints">${strip}</div>
 <p class="a-caption">单位 Gb/s。边框内的端口整组退出，虚线标出使剩余带宽最小的一类。</p>
 <div class="scroll" tabindex="0" role="region" aria-label="端口分配"><table><thead><tr><th>每组速率</th><th>可用组数</th><th>给 A</th><th>给 B</th></tr></thead>
 <tbody>${obs.classes.map(([speeds, n]: [number[], number], i: number) => `<tr><th scope="row">${speeds.join(" + ")}</th><td>${n}</td><td>${plan[2 * i]}</td><td>${plan[2 * i + 1]}</td></tr>`).join("")}</tbody></table></div>`;
}

function switchPlan(el: HTMLElement, item: Row, move: Row) {
  const plan = move.design.plan;
  const rule = item.profile.recipe;
  const zones = ["A", "B", "C"];
  const rating = (i: number) => rule.study.options[plan[2 * i] - 1];
  const list: Row[] = move.decision.checks;
  const fields = zones.map((name, i) => {
    const [va, w, g] = rating(i),
      n = plan[2 * i + 1];
    return `<tr><th scope="row">${name} 区</th><td>${n} 台</td><td>${fmt(va / 1000)} kVA</td><td>${fmt(w / 1000)} kW</td><td>${fmt((n * g) / 1000)} kg</td></tr>`;
  });
  el.innerHTML = `<div class="scroll" tabindex="0" role="region" aria-label="电源分区"><table><thead><tr><th>区域</th><th>数量</th><th>单机视在</th><th>单机有功</th><th>总质量</th></tr></thead><tbody>${fields.join("")}</tbody></table></div>
 <div class="l-zones">${zones
   .map((k) => {
     const a = list.filter((v) => v.rule.startsWith("loss_" + k + "/"));
     return `<div><span>${k} 区退出</span><b>${a.filter((v) => v.status === "pass").length} / ${a.length} 项通过</b></div>`;
   })
   .join("")}</div>`;
}
function plant(el: HTMLElement, item: Row, move: Row) {
  const modes = ["无备用", "风冷独备", "液冷独备", "两侧各一备", "共用一备"];
  const plan = move.design.plan;
  const demand = item.profile.recipe.observed.design_kw;
  el.innerHTML = `<div class="l-blueprints">${["风冷", "液冷"].map((name, i) => `<div><h4>${name}支路</h4><span>${fmt(demand[i])} kW</span><b>${plan[2 * i] ? `第 ${plan[2 * i]} 型 · ${plan[2 * i + 1]} 列运行` : "无此项需求"}</b></div>`).join("")}</div>
 <p class="a-caption">${modes[plan[4]]} · 检查两种冷凝器进水温度</p>`;
}
function power(el: HTMLElement, item: Row, move: Row) {
  if (!move.view) {
    el.innerHTML = `<p>各区 UPS 数量 ${move.design.plan.filter((_: number, i: number) => i >= 3 && i % 2).join(" · ")} 台</p><p>每区上限 ${item.profile.recipe.study.maximum_per_zone} 台</p>`;
    return;
  }
  const first = String(
    Math.max(
      0,
      move.view.states.findIndex((r: Row) => r.deficit > 0),
    ),
  );
  el.innerHTML = `${toggles("zone", Object.fromEntries(states.map((v, i) => [String(i), v])), first, "供电工况")}<div id="l-power"></div>`;
  function draw(v: string) {
    choice(el, "zone", v);
    get("#l-power", el).innerHTML = powerDiagram(item, move, Number(v));
  }
  attach(el, "zone", draw);
  draw(first);
}
const render: Record<string, (el: HTMLElement, item: Row, move: Row) => void> = {
  declared: layout,
  central: plant,
  joint: power,
  dualfeed: switchPlan,
  cabinet: cabinets,
  planes,
};
export function comparePlans(node: HTMLElement, model: Row, select: (role: string) => void) {
  const item = model.item,
    k = item.scope;
  const buttons = Object.fromEntries(
    Object.entries(roles).filter(([name]) => Object.hasOwn(model.options, name)),
  );
  node.innerHTML = `<div class="l-roles">${toggles("plan", buttons, "reference", "对照方案")}</div><div class="l-plan"></div>`;
  function show(role: string) {
    choice(node, "plan", role);
    const entry = model.options[role],
      verdict = entry.decision,
      merit = entry.merit;
    const failure = verdict.checks.find((v: Row) => v.status !== "pass");
    const value = verdict.quality?.value;
    const status = verdict.status;
    get(".l-plan", node).innerHTML = `<div class="l-result" aria-live="polite">
    <div><span>硬约束</span><b data-verdict="${status}" class="${status === "pass" ? "a-good" : "a-fail"}">${statusName(status)}</b></div>
    <div><span>${labels[k]}</span><b>${value == null ? "未计分" : cost(value, k)}</b></div>
    <div><span>优化下界</span><b>${cost(merit.bound, k)}</b></div>
    <div><span>奖励</span><b>${verdict.reward}</b></div></div>
   ${failure ? `<div class="l-failure">未满足 ${failure.objects ? "布局 " + (failure.objects[0] + 1) + " · " : ""}${s(label(failure.rule, k))}</div>` : ""}
   <div class="l-diagram"></div>
   <p class="a-caption">${bounds[k]}</p>
   ${checks(item, entry)}`;
    render[k](get(".l-diagram", node), item, entry);
    select(role);
  }
  attach(node, "plan", show);
  show("reference");
}
