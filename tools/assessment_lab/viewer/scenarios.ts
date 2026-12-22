/** Each diagram belongs to an issued contract. Selection changes the observation shown, never its grade. */
import { gunzipSync } from "fflate";
import {
  s,
  fmt,
  read,
  unpack,
  unwrap,
  get,
  all,
  toggles,
  options,
  attach,
  icon,
  download,
  statusName,
  type Row,
} from "./base";
import {
  followContact,
  powerDiagram,
  keyDiagram,
  plateDiagram,
  states,
  address,
} from "./action_views";

const scopes: Record<string, string> = {
  joint: "供电切换",
  paired: "实板配准",
  declared: "声明键位",
  clearance: "板件排料",
};
const side: Record<string, string> = {
  left: "左侧",
  right: "右侧",
  full: "完整配准",
  all: "声明布局",
};
const cohort: Record<string, string> = { dev: "开发", first: "首次留出", second: "独立复验" };
const kinds: Record<string, string> = {
  site: "站点",
  directory: "设施目录",
  reference: "参考设计",
};
const intro: Record<string, string> = {
  joint: "约束覆盖正常和单区退出时的稳态容量。切换时间、电池续航和启动冲击另需验证。",
  paired: "按已配准的开关位置与电气分组检查理想故障。行程、焊接质量和固件实测另需验证。",
  declared: "按固件声明的位置检查检测方案。键位来自布局文件，未作实物配准。",
  clearance: "检查两件外轮廓的间距、边界和尺寸。铜层、工艺孔与装配需另外校核。",
};
const focusBars = (node: HTMLElement, name: string, now: string) =>
  all("[data-" + name + "]", node).forEach((p) =>
    p.setAttribute("aria-pressed", String(p.getAttribute("data-" + name) === now)),
  );
let loaded: Row | undefined;
const titles = (item: Row) => {
  const o = item.source;
  if (item.scope === "joint") {
    const label = o.name === o.locator ? o.scope[2].split("/").at(-1) + " · " : o.name + " · ";
    return `${label}${kinds[o.kind]} · 计算负荷 ${fmt(o.load.stress_w / 1000, 3)} kW · 第 ${o.page} 页`;
  }
  return item.scope === "clearance"
    ? `${o.name} · ${o.locator.split("/").at(-1)}`
    : `${o.name} · ${side[o.side]} · ${item.profile.recipe.observed.variants[0].length} 键`;
};
const roleLabels = (scope: string): Record<string, string> => {
  if (scope === "joint")
    return {
      separate1: "分项 · AB",
      separate2: "分项 · BC",
      separate3: "分项 · CA",
      best: "联合最优",
      turn: "独立求解",
      other: "增配",
      defect: "削减容量",
    };
  if (scope === "clearance")
    return {
      best: "最小面积",
      turn: "独立求解",
      other: "放宽板材",
      trim: "收窄 1 mm",
      defect: "两件相叠",
    };
  return { best: "最少周期", order: "变更顺序", other: "较多周期", defect: "删去一次双键" };
};
const labelFor = (scope: string, role: string) => roleLabels(scope)[role];
function numberOf(v: Row, item: Row) {
  if (v.decision.status !== "pass") return "—";
  const value = v.decision.quality.value;
  if (item.scope === "joint") {
    const [mass, cold] = item.profile.recipe.observed.reference;
    return fmt(value / mass / cold, 5);
  }
  return fmt(value) + (item.scope === "clearance" ? " mm²" : " 周期");
}
const lookup: Record<string, string> = {
  interpart: "件间排除区",
  combined_edge_x: "横向合计余量",
  combined_edge_y: "纵向合计余量",
  short: "母板短边",
  long: "母板长边",
  unique_response: "读数可辨识",
  cycle_budget: "检测周期",
};
function requirement(r: Row) {
  if (r.rule.startsWith("loss_")) {
    return [r.rule[5] + " 区退出", fmt(r.value / 30000, 4) + " kW", "可调余量 ≥ 0"];
  }
  if (r.rule === "unique_response" || r.rule === "cycle_budget") {
    return [
      `布局 ${r.objects[0] + 1} · ${lookup[r.rule]}`,
      fmt(r.actual),
      (r.rule === "unique_response" ? "= " : "≤ ") + fmt(r.required),
    ];
  }
  if (r.rule === "interpart") return [lookup[r.rule], r.value ? "有冲突" : "无冲突", "无冲突"];
  const mm = (v: number) => fmt(v / (r.unit === "um" ? 1000 : 1), 3);
  const band =
    r.minimum != null && r.maximum != null
      ? mm(r.minimum) + "–" + mm(r.maximum)
      : r.minimum != null
        ? "≥ " + mm(r.minimum)
        : "≤ " + mm(r.maximum);
  return [lookup[r.rule] || r.rule, mm(r.value) + " mm", band + " mm"];
}
function review(item: Row, entry: Row, role: string) {
  const result = entry.options[role],
    decision = result.decision,
    scope = item.scope;
  const ratio = result.merit.exact_ratio;
  const text = scope === "joint" ? "联合指数" : scope === "clearance" ? "板材面积" : "整套检测";
  const body = decision.checks
    .map((r: Row, i: number) => {
      const [title, value, limit] = requirement(r);
      const attrs = r.rule.startsWith("loss_")
        ? `data-outage="${i + 1}"`
        : r.objects
          ? `data-configuration="${r.objects[0]}"`
          : "";
      return `<${attrs ? "button" : "div"} ${attrs} data-hard="${s(r.rule)}" data-condition="${r.status}"><span>${s(title)}<small>${s(limit)}</small></span><span>${s(value)}<small class="${r.status === "pass" ? "a-good" : "a-fail"}">${statusName(r.status)}</small></span></${attrs ? "button" : "div"}>`;
    })
    .join("");
  const variants = Object.entries(roleLabels(scope))
    .map(([id, name]) => {
      const pick = entry.options[id];
      return `<button type="button" class="a-compare" data-candidate="${id}" aria-pressed="${role === id}"><span>${s(name)}</span><span class="${pick.decision.reward ? "a-good" : "a-fail"}">${pick.decision.reward ? s(numberOf(pick, item)) : "未通过"}</span></button>`;
    })
    .join("");
  const equal =
    role === "turn" && JSON.stringify(result.design) === JSON.stringify(entry.options.best.design);
  return `<div class="a-assessment ${decision.reward ? "" : "is-failure"}" data-verdict="${s(decision.status)}">
   <div class="a-glance"><strong>${s(labelFor(scope, role))}</strong><b>${statusName(decision.status)}</b></div>
   ${ratio ? `<div class="a-score"><span>${s(text)}<b>${s(numberOf(result, item))}</b></span><span>相对最优效率<b>${fmt((ratio[0] * 100) / ratio[1], 3)}%</b></span></div>` : `<p>${decision.checks.filter((q: Row) => q.status !== "pass").length} 项硬约束未通过，质量不计分。</p>`}
  </div>
  ${equal ? '<p class="a-caption">两种求解法得到同一方案。</p>' : ""}
  <h3>逐项检查</h3><div class="a-constraints">${body}</div>
  <h3>方案对照 <small>${s(text)}越小越好</small></h3>${variants}
  ${scope === "joint" ? '<p class="a-caption">联合指数为供电柜总质量与冷源指数各自除以分项最低值后的和。两项同时达到最低时为 2。</p>' : ""}`;
}
function provenance(id: string, item: Row, selected: Row) {
  const src = item.source;
  const fields: Record<string, string> = {
    资料: src.name,
    出处: src.locator,
    原件指纹: src.source,
    任务: item.task,
    决策类: item.form,
    合同: item.profile.digest,
    评估器: item.engine,
    裁决: selected.decision.digest,
    最优性证明: item.certificate.digest,
  };
  if (src.board) fields["关联板件"] = src.board;
  if (src.trace) {
    fields["负荷证据"] = src.trace;
    fields["负荷范围"] = src.scope.join(" · ");
  }
  if (src.load) {
    const [num, den] = src.load.rated_w;
    const [n, d] = src.load.half_step_w;
    fields["负荷取值"] =
      `原值 ${fmt(num / den / 1000, 6)} kW，半分度 ${fmt(n / d / 1000, 6)} kW，计算值 ${fmt(src.load.stress_w / 1000, 6)} kW`;
  }
  if (src.guide) fields["硬件说明"] = src.guide;
  if (src.aliases) fields["已登记路径"] = src.aliases.map((v: string[]) => v.join("/")).join(" · ");
  return `<details class="panel a-provenance"><summary>原件、设计输入与裁决依据</summary><dl>${Object.entries(
    fields,
  )
    .map(([n, v]) => `<div><dt>${s(n)}</dt><dd>${s(v)}</dd></div>`)
    .join("")}
 <div><dt>当前提交</dt><dd>${s(JSON.stringify(selected.design))}</dd></div><div><dt>复算编号</dt><dd>${s(id)}</dd></div></dl></details>`;
}
export function scenarios(root: HTMLElement, args: string[]) {
  loaded ??= read(gunzipSync(unpack(unwrap("actions"))));
  const book = loaded!;
  const catalog: Record<string, Row> = book.scenarios;
  let scope = Object.hasOwn(scopes, args[0]) ? args[0] : "joint";
  let selected = args[1] || "",
    role = args[2] || "",
    state = 0,
    layout = 0,
    step = 0,
    chosen = 0,
    show = false;
  let timer = 0,
    ids: string[] = [];
  function halt() {
    window.clearInterval(timer);
    timer = 0;
    const btn = get("#a-play", root);
    if (btn) {
      btn.textContent = "播放";
      btn.setAttribute("aria-pressed", "false");
    }
  }
  function updateUrl() {
    const hash = "#study/scenarios/" + [scope, selected, role].join("/");
    try {
      if (location.hash !== hash) history.replaceState(null, "", hash);
    } catch {
      /* Selection remains usable without history. */
    }
  }
  root.innerHTML = `<div class="x-row x-title a-heading"><div><h1>方案与故障</h1><p>同一任务切换设计，逐项对照裁决。</p></div>
   ${toggles("scenario", scopes, scope, "工程问题")}</div>
   <div class="a-pick panel"><label>查找任务<input type="search" id="a-search" placeholder="名称、路径、合同或负荷" autocomplete="off"></label>
    <label><span id="a-count">任务</span><select id="a-task"></select></label>
    <div class="buttons"><button class="button subtle" id="a-prev">上一题</button><button class="button subtle" id="a-next">下一题</button></div>
    <button id="a-download" class="button primary">${icon("export", 16)} 下载复算文件</button></div>
   <div class="a-content"></div>`;
  const area = get(".a-content", root),
    field = get<HTMLInputElement>("#a-search", root),
    list = get<HTMLSelectElement>("#a-task", root);
  const keysOnly = () => scope === "paired" || scope === "declared";
  const initial = () => (scope === "joint" ? "separate1" : keysOnly() ? "defect" : "best");
  function moveFocus(key: string) {
    const el = get(key, area);
    el?.focus({ preventScroll: true });
  }
  function showDetails(focus = "") {
    halt();
    const entry = catalog[selected],
      item = entry.item,
      result = entry.options[role];
    const facts = item.profile.recipe.observed;
    const v = result.view;
    const open = get<HTMLDetailsElement>(".a-provenance", area)?.open;
    const layers: Row[] = v.layouts || [];
    const menu = keysOnly()
      ? `<div class="a-settings"><label>布局<select id="a-layout">${options(Object.fromEntries(layers.map((_, i) => [String(i), `${i + 1} · ${facts.variants[i].length} 键`])), String(layout))}</select></label><label>选定键<select id="a-key">${options(Object.fromEntries(facts.variants[layout].map((key: number[], i: number) => [String(i), `${i + 1} · ${address(key)}`])), String(chosen))}</select></label></div>
    <div class="a-stepper"><button id="a-play" class="button" aria-pressed="false">播放</button><button id="a-minus" class="button subtle">上一步</button>
    <input type="range" aria-label="检测步骤" id="a-motion" min="0" max="${layers[layout].program.length - 1}" value="${step}"><button id="a-plus" class="button subtle">下一步</button></div>`
      : scope === "joint"
        ? toggles(
            "power",
            Object.fromEntries(states.map((v, i) => [i, v])),
            String(state),
            "切换供电工况",
          )
        : `<label class="a-frame"><input id="a-reference" type="checkbox" ${show ? "checked" : ""}>显示两件的定位框</label>`;
    area.innerHTML = `<div class="a-pair">
     <section class="panel a-inspect"><div class="a-context"><span>${cohort[item.phase]} · ${scopes[scope]}</span><span>${s(item.task)}</span></div>
      <h2>${s(titles(item))}</h2><div class="a-mini" role="status"><strong class="${result.decision.reward ? "a-good" : "a-fail"}">${s(labelFor(scope, role))} · ${statusName(result.decision.status)}</strong>${result.decision.reward ? s(numberOf(result, item)) : `${result.decision.checks.filter((v: Row) => v.status !== "pass").length} 项未通过`}</div><div class="a-switch">${toggles("role", roleLabels(scope), role, "选择设计")}</div>
      <div class="a-selector">${menu}</div><div class="a-visual"></div>
      <p class="a-scope">${scope === "joint" ? `原文负荷 ${fmt(item.source.load.rated_w[0] / item.source.load.rated_w[1] / 1000, 6)} kW，按标注精度上浮半个分度。 ` : ""}${intro[scope]}</p></section>
      <aside class="panel a-tests"  aria-label="评估器裁决">${review(item, entry, role)}</aside></div>
      ${provenance(selected, item, result)}`;
    if (open) get<HTMLDetailsElement>(".a-provenance", area).open = true;
    const strip = get(".a-visual", area);
    function draw(focusKey = false) {
      if (keysOnly()) {
        get<HTMLInputElement>("#a-motion", area).value = String(step);
        get<HTMLSelectElement>("#a-key", area).value = String(chosen);
        const offset = get(".a-figure", strip)?.scrollLeft || 0;
        strip.innerHTML = keyDiagram(item, result, layout, step, chosen);
        get(".a-figure", strip).scrollLeft = offset;
        followContact(strip, layers[layout].program[step], focusKey ? chosen : undefined);
        attach(strip, "position", (idx) => {
          halt();
          chosen = Number(idx);
          draw(true);
        });
      } else if (scope === "joint") {
        const more = get<HTMLDetailsElement>("details", strip)?.open;
        const offset = get(".a-figure", strip)?.scrollLeft || 0;
        strip.innerHTML = powerDiagram(item, result, state);
        get(".a-figure", strip).scrollLeft = offset;
        if (more) get<HTMLDetailsElement>("details", strip).open = true;
        focusBars(area, "power", String(state));
        all("[data-outage]", area).forEach((n) =>
          n.setAttribute("aria-pressed", String(Number(n.dataset.outage) === state)),
        );
      } else strip.innerHTML = plateDiagram(item, result, show);
    }
    draw(keysOnly() && layers[layout].missed.length > 0);
    for (const key of ["role", "candidate"])
      attach(area, key, (t) => {
        if (t === role) return;
        role = t;
        reset(false);
        showDetails(`[data-${key}="${t}"]`);
      });
    for (const key of ["power", "outage"])
      attach(area, key, (t) => {
        state = Number(t);
        draw();
      });
    if (scope === "clearance")
      get<HTMLInputElement>("#a-reference", area).onchange = (e) => {
        show = (e.target as HTMLInputElement).checked;
        draw();
      };
    if (keysOnly()) {
      for (const n of all("[data-configuration]", area))
        n.setAttribute("aria-pressed", String(Number(n.dataset.configuration) === layout));
      const n = layers[layout].program.length;
      function move(delta: number) {
        halt();
        step = (step + delta + n) % n;
        draw();
      }
      function shift(i: number) {
        layout = i;
        step = 0;
        chosen = layers[i].missed[0]?.[0] ?? 0;
        showDetails("#a-layout");
      }
      attach(area, "configuration", (i) => shift(Number(i)));
      get<HTMLSelectElement>("#a-layout", area).onchange = (e) =>
        shift(Number((e.target as HTMLSelectElement).value));
      get<HTMLSelectElement>("#a-key", area).onchange = (e) => {
        halt();
        chosen = Number((e.target as HTMLSelectElement).value);
        draw(true);
      };
      get<HTMLInputElement>("#a-motion", area).oninput = (e) => {
        halt();
        step = Number((e.target as HTMLInputElement).value);
        draw();
      };
      get("#a-minus", area).onclick = () => move(-1);
      get("#a-plus", area).onclick = () => move(1);
      const play = get("#a-play", area);
      play.onclick = () => {
        if (timer) {
          halt();
          return;
        }
        if (step === n - 1) {
          step = 0;
          draw();
        }
        play.textContent = "暂停";
        play.setAttribute("aria-pressed", "true");
        timer = window.setInterval(() => {
          if (!play.isConnected || document.hidden) {
            halt();
            return;
          }
          if (step < n - 1) {
            step++;
            draw();
          }
          if (step >= n - 1) halt();
        }, 850);
      };
    }
    if (focus) moveFocus(focus);
    updateUrl();
  }
  function reset(allChanges = true) {
    if (allChanges) layout = 0;
    const data = catalog[selected].options[role].view;
    if (keysOnly()) {
      layout = Math.min(layout, data.layouts.length - 1);
      if (allChanges && role === "defect")
        layout = Math.max(
          0,
          data.layouts.findIndex((v: Row) => v.missed.length),
        );
      if (allChanges) {
        chosen = data.layouts[layout].missed[0]?.[0] ?? 0;
        step = 0;
      } else step = Math.min(step, data.layouts[layout].program.length - 1);
    }
    if (scope === "joint" && allChanges) {
      const first = data.states.findIndex((v: Row) => v.deficit > 0);
      state = first < 0 ? 0 : first;
    }
  }
  function select(id: string, keep = false) {
    selected = id;
    list.value = id;
    if (!keep || !Object.hasOwn(catalog[selected].options, role)) role = initial();
    reset();
    showDetails();
  }
  function filter() {
    halt();
    const q = field.value.trim().toLowerCase();
    ids = Object.keys(catalog)
      .filter((k) => {
        const i = catalog[k].item;
        if (i.scope !== scope) return false;
        return (
          !q ||
          [
            titles(i),
            i.task,
            i.profile.digest,
            i.form,
            i.source.source,
            i.source.locator,
            i.source.load?.stress_w,
            i.source.load?.stress_w / 1000,
            i.source.scope?.join(" "),
            i.source.name,
            i.source.board,
            i.source.guide,
            k,
          ]
            .join(" ")
            .toLowerCase()
            .includes(q)
        );
      })
      .sort((a, b) => {
        const x = catalog[a].item,
          y = catalog[b].item;
        if (scope === "joint") {
          const diff =
            x.source.permitted.length - y.source.permitted.length ||
            y.source.load.stress_w - x.source.load.stress_w;
          if (diff) return diff;
        }
        return titles(x).localeCompare(titles(y), "zh-CN") || a.localeCompare(b);
      });
    get("#a-count", root).textContent = `${ids.length} 道任务`;
    list.innerHTML = options(
      Object.fromEntries(ids.map((id, i) => [id, `${i + 1}. ${titles(catalog[id].item)}`])),
      selected,
    );
    list.disabled = !ids.length;
    get<HTMLButtonElement>("#a-download", root).disabled = !ids.length;
    for (const id of ["#a-prev", "#a-next"])
      get<HTMLButtonElement>(id, root).disabled = ids.length < 2;
    if (!ids.length) {
      area.innerHTML =
        '<p role="status" class="panel a-empty">没有匹配的任务。<button class="link" id="a-clear">清除搜索</button></p>';
      get("#a-clear", root).onclick = () => {
        field.value = "";
        filter();
        field.focus();
      };
      return;
    }
    select(ids.includes(selected) ? selected : ids[0], true);
  }
  attach(root, "scenario", (v) => {
    if (v === scope) return;
    scope = v;
    role = initial();
    field.value = "";
    show = false;
    focusBars(root, "scenario", scope);
    filter();
  });
  field.oninput = () => filter();
  list.onchange = () => select(list.value, true);
  get("#a-prev", root).onclick = () =>
    select(ids[(ids.indexOf(selected) + ids.length - 1) % ids.length], true);
  get("#a-next", root).onclick = () => select(ids[(ids.indexOf(selected) + 1) % ids.length], true);
  get("#a-download", root).onclick = () => {
    const data = catalog[selected];
    const output = {
      format: "texsys.action.export/1",
      identity: book.identity,
      uid: selected,
      role,
      item: data.item,
      result: data.options[role],
    };
    download(
      JSON.stringify(output) + "\n",
      `texsys-${scope}-${selected}-${role}.json`,
      "application/json",
    );
  };
  filter();
}
