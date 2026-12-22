import {
  subjects,
  allKeys,
  tasks,
  stages,
  descriptions,
  family,
  outcome,
  icon,
  fmt,
  options,
  s,
  language,
  codeGroup,
  attach,
  get,
  hero,
  tally,
  labelIssue,
} from "./base";
import { batches, included } from "./study";
const cohorts = { all: "全部来源", ...batches, ...descriptions };
let lastRoute = "";
let filter = { scope: "all", stage: "", kind: "", query: "", index: 1 };
export const worklist = { ids: [] as string[], returnTo: "catalog", previousScroll: 0 };
const size = 20;
const sort = (keys: string[]) =>
  keys.sort((a, b) =>
    a.includes("/diagnose") === b.includes("/diagnose")
      ? a.localeCompare(b)
      : a.includes("/diagnose")
        ? 1
        : -1,
  );
export const kindName = (key: string) =>
  family[tasks[key].family][0] + (key.match(/\d{2}$/)?.[0] ? " · " + key.slice(-2) : "");
export const filterBox = (
  label: string,
  id: string,
  collection: Record<string, string>,
  value: string,
) =>
  `<label class="filter"><span class="vh">${s(label)}</span><select id="${id}" aria-label="${s(label)}">${options(collection, value)}</select>${icon("down", 16)}</label>`;
export function catalog(root: HTMLElement, args: string[], cameFrom: string) {
  const route = args.join("/");
  if (!Object.hasOwn(cohorts, args[0])) args[0] = "all";
  if (route !== lastRoute || cameFrom === "study") {
    filter = {
      scope: args[0],
      stage: args[1] === "new" ? "new" : Object.hasOwn(stages, args[1]) ? args[1] : "",
      kind: "",
      query: "",
      index: 1,
    };
    worklist.previousScroll = 0;
  }
  lastRoute = route;
  worklist.returnTo = "catalog" + (route ? "/" + route : "");
  const kinds: Record<string, string> = Object.fromEntries(
    Object.entries(family).map(([k, v]) => [k, v[0]]),
  );
  const result = { ...stages, new: "只看问题代表" };
  let rows: { id: string; keys: string[] }[] = [];
  root.innerHTML = `<div class="page">
 ${hero("原始资料与判定", "资料目录", "检索产品、原件和配置。选择一行查看任务，未出题的记录保留原始阻塞原因。")}
 <section class="panel directory">
 <div class="toolbar">
   <label class="search">${icon("search")}<input id="query" aria-label="查找编号、产品、来源或问题类" type="search" value="${s(filter.query)}" placeholder="编号、产品、来源或问题类"><kbd>⌘ K</kbd></label>
   ${filterBox("来源分组", "cohort", cohorts, filter.scope)}${filterBox("处置状态", "stage", { "": "全部状态", ...result }, filter.stage)}${filterBox("任务家族", "kind", { "": "全部任务", ...kinds }, filter.kind)}
   <button class="button subtle" data-reset="all">${icon("restart", 16)}重置</button>
 </div>
 <div class="count-line" role="status" id="count"></div>
 <div id="rows"></div><div id="pager" class="pager"></div></section></div>`;
  const refresh = () => {
    const terms = filter.query.trim().toLowerCase().split(/\s+/);
    rows = [];
    for (const id of allKeys) {
      const m = subjects[id];
      if (
        !included(id, filter.scope) ||
        (filter.stage && filter.stage !== "new" && m.disposition !== filter.stage)
      )
        continue;
      const keys = sort(m.tasks.map((t: string) => id + "/" + t)).filter(
        (k) =>
          (!filter.kind || tasks[k].family === filter.kind) &&
          (filter.stage !== "new" || tasks[k].equivalent === k),
      );
      if (!keys.length && (filter.kind || filter.stage === "new")) continue;
      const value = [
        id,
        m.label,
        m.source,
        language[m.kind],
        ...m.blockers.map(labelIssue),
        ...keys.map((k) => k + " " + kindName(k) + " " + tasks[k].equivalent),
        ...Object.values(m.details.fields ?? {}),
      ]
        .join(" ")
        .toLowerCase();
      if (terms.every((w) => value.includes(w))) rows.push({ id, keys });
    }
    rows.sort((a, b) => {
      const prefix = [
        "K",
        "A",
        "R",
        "Y",
        "Z",
        "W",
        "X",
        "U",
        "B",
        "P",
        "C",
        "H",
        "D",
        "J",
        "M",
        "N",
        "V51",
        "V60",
        "V61",
      ];
      return (
        prefix.indexOf(codeGroup(a.id)) - prefix.indexOf(codeGroup(b.id)) ||
        a.id.localeCompare(b.id)
      );
    });
    worklist.ids = rows.map((v) => v.id);
    const gathered = rows.flatMap((v) => v.keys);
    get("#count").textContent =
      `${fmt(rows.length)} 份资料 · ${fmt(gathered.length)} 个任务实例 · ${fmt(tally(gathered))} 个问题类`;
    const max = Math.ceil(rows.length / size);
    filter.index = Math.min(Math.max(1, filter.index), Math.max(1, max));
    const frag = rows.slice((filter.index - 1) * size, filter.index * size);
    get("#rows").innerHTML = frag.length
      ? `<div class="dir-row dir-label"><span>编号</span><span>对象与来源</span><span>输入</span><span>状态</span><span>任务与问题</span><span>实例</span></div>${frag
          .map(({ id, keys }) => {
            const m = subjects[id];
            const offered = [...new Set(keys.map((k) => family[tasks[k].family][0]))];
            const why = m.blockers[0] ? labelIssue(m.blockers[0]) : "无可执行任务";
            const desc = offered.length ? offered.join("、") : why;
            return `<a class="dir-row item" href="#library/${s(keys[0] ?? id)}">
       <code>${s(id)}</code><span class="dir-title"><b>${s(m.label)}</b><small>${s(descriptions[codeGroup(id)])}</small></span>
       <span class="input-type">${s(language[m.kind])}</span>${outcome(m.disposition)}
       <span class="tasks-text">${s(desc)}</span><span class="amount">${keys.length} ${icon("right", 16)}</span></a>`;
          })
          .join("")}`
      : `<div class="blank"><h2>没有匹配的资料</h2><p>可更换关键词或清除筛选条件。</p><button class="button" data-clear="all">清除筛选</button></div>`;
    get("#pager").innerHTML =
      max > 1
        ? `<button class="button" data-page="${filter.index - 1}" ${filter.index === 1 ? "disabled" : ""}>${icon("left", 16)}上一页</button><span>${filter.index} / ${max}</span><button class="button" data-page="${filter.index + 1}" ${filter.index === max ? "disabled" : ""}>下一页${icon("right", 16)}</button>`
        : "";
    attach(get("#pager"), "page", (v) => {
      filter.index = Number(v);
      refresh();
      get(".directory").scrollIntoView();
      get<HTMLAnchorElement>(".dir-row.item").focus({ preventScroll: true });
    });
    attach(get("#rows"), "clear", () => get("[data-reset]").click());
    for (const a of root.querySelectorAll<HTMLAnchorElement>(".item"))
      a.onclick = () => {
        worklist.previousScroll = window.scrollY;
      };
  };
  const update = () => {
    filter.index = 1;
    refresh();
  };
  const q = get<HTMLInputElement>("#query");
  q.oninput = (e) => {
    if ((e as InputEvent).isComposing) return;
    filter.query = q.value;
    update();
  };
  q.addEventListener("compositionend", () => {
    filter.query = q.value;
    update();
  });
  const sel = (id: string) => get<HTMLSelectElement>(id);
  sel("#cohort").onchange = (e) => {
    filter.scope = (e.target as HTMLSelectElement).value;
    update();
  };
  sel("#stage").onchange = (e) => {
    filter.stage = (e.target as HTMLSelectElement).value;
    update();
  };
  sel("#kind").onchange = (e) => {
    filter.kind = (e.target as HTMLSelectElement).value;
    update();
  };
  attach(root, "reset", () => {
    filter.scope = sel("#cohort").value = "all";
    filter.query = q.value = "";
    filter.stage = sel("#stage").value = "";
    filter.kind = sel("#kind").value = "";
    update();
    q.focus();
  });
  refresh();
  if (cameFrom === "library" && worklist.previousScroll > 0)
    requestAnimationFrame(() => scrollTo(0, worklist.previousScroll));
}
export function pathBack(code: string) {
  return worklist.ids.includes(code) ? worklist.returnTo : "catalog/" + codeGroup(code);
}
export function related(code: string) {
  const neighbors = worklist.ids.includes(code)
    ? worklist.ids
    : allKeys.filter((k) => codeGroup(k) === codeGroup(code));
  const idx = neighbors.indexOf(code);
  return `<div class="neighbors"><span>${idx + 1} / ${neighbors.length}</span>${[
    [-1, "left", "上一份"],
    [1, "right", "下一份"],
  ]
    .map(([delta, i, label]) => {
      const ref = neighbors[idx + Number(delta)];
      return ref
        ? `<a class="square" aria-label="${label}" title="${label}" href="#library/${ref}">${icon(String(i))}</a>`
        : `<button class="square" aria-label="${label}" disabled>${icon(String(i))}</button>`;
    })
    .join("")}</div>`;
}
