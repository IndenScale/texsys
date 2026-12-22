/** Source counts, task coverage, and model variation are different measurements. */
import {
  evidence,
  records,
  type Row,
  get,
  all,
  icon,
  s,
  fmt,
  pct,
  attach,
  toggles,
  options,
  download,
  statusName,
} from "./base";
import { study } from "./study";
import { scenarios } from "./scenarios";
import { tracePanel, traceBrowser } from "./lineage";
import { cases } from "./choices";
const batch = evidence.catalogues,
  model = evidence.issuance.repetitions;
const phases: Record<string, string> = { dev: "开发", first: "首次留出", second: "独立复验" };
const families: Record<string, string> = { racksteps: "机架配载", directbanks: "键盘扩展" };
const sources: Record<string, string> = {
  device: "设备上架",
  rack: "机架承载",
  keyboard: "键盘扩展",
};
const samples: Record<string, string> = {
  corridor: "互连通道",
  heatreuse: "余热利用",
  "indexed-layout": "双头检具",
  multiscan: "控制器接线",
  "power-channels": "电力通道",
};
const channels: Record<string, string> = { direct: "直接设计", program: "隔离程序" };
const paths: Record<string, string> = {
  coverage: "能力覆盖",
  lineage: "原件追溯",
  scenarios: "方案与故障",
  choices: "设计与反例",
  repeats: "同题重测",
  replay: "隔离运行",
  history: "回归基线",
};
let phase = "all",
  lane = "racksteps",
  term = "",
  subject = "",
  arm = "program",
  group = "power-channels",
  filter = "all";

const bar = (n: number, total: number, css = "") =>
  `<span class="x-bar ${css}"><i style="width:${total ? Math.min(100, (100 * n) / total) : 0}%"></i></span>`;
function save(name: string, record: unknown) {
  download(JSON.stringify(record, null, 2) + "\n", "texsys-" + name + ".json", "application/json");
}
function metrics() {
  const a = evidence.origin,
    q = evidence.trials;
  const rows = evidence.rows.filter((r: Row) => r.version === 5).slice(0, 3);
  return `<div class="metrics x-metrics">${rows.map((v: Row) => `<a href="#study/history"><span class="stat-value">${v.issued}<small> / ${v.n}</small></span><span class="stat-label">${s(v.label)}</span><small>首批可出题 · ${v.classes} 个决策类</small></a>`).join("")}
 <a href="#study/replay"><span class="stat-value">${fmt(q.invocations)}</span><span class="stat-label">独立运行</span><small>首轮扩展可出题 ${a.expanded.verified} / ${a.expanded.total}</small></a></div>`;
}
function sourceChart() {
  const data = phase === "all" ? batch.totals : batch.phases[phase].sources;
  return Object.entries(sources)
    .map(([id, label]) => {
      const d = data[id];
      return `<a class="x-source" data-source="${id}" href="#study/choices/${id}/${phase}">
    <div class="x-row"><strong>${label}</strong><span class="x-anchor">查看声明 ${icon("open", 14)}</span></div>
    <div class="x-major"><b>${fmt(d.tasks)}</b><span>/ ${fmt(d.n)} 可出题</span></div>
    ${[
      ["读取", d.read],
      ["参数齐备", d.projected],
      ["可出题", d.tasks],
    ]
      .map(
        ([name, n]) =>
          `<div class="x-measure"><span>${name}</span>${bar(n, d.n)}<b>${fmt(n)}</b></div>`,
      )
      .join("")}
    <div class="x-row x-notes"><span>${fmt(d.entities)} 个型号标识</span><strong>${d.forms} 类决策</strong></div></a>`;
    })
    .join("");
}
function supportChart() {
  const current = Object.entries(phases).map(([k, name]) => {
    const v = batch.phases[k].profiles[lane];
    return {
      k,
      name,
      full: v.support.frequency_support.records,
      fresh: v.support.frequency_support.new,
    };
  });
  return `<div class="x-comparisons">${current
    .map(
      ({ k, name, full, fresh }) =>
        `<a class="x-compare" href="#study/choices/${lane === "racksteps" ? "facility" : "keyboard"}/${k}/uniform">
   <span>${name}</span>${[full, fresh].map((v, i) => `<div class="x-cells"><span>${i ? "新增决策类" : "可出题声明"}</span>${v.total ? `<strong>${fmt(v.passed)} / ${fmt(v.total)}</strong>${bar(v.passed, v.total, i ? "fresh" : "prior")}` : '<span class="x-gap">无新增类</span>'}</div>`).join("")}
  </a>`,
    )
    .join("")}</div>`;
}
function historyTable(target: HTMLElement) {
  const body = get("[data-rows]", target);
  const rows = evidence.rows.filter(
    (r: Row) =>
      !term || [r.label, r.unit, r.phase, "V" + r.version].join(" ").toLowerCase().includes(term),
  );
  get("[data-count]", target).textContent = rows.length + " 组";
  body.innerHTML =
    rows
      .map(
        (r: Row) =>
          `<tr><td>${r.version}</td><th scope="row">${s(r.label)}</th><td>${s(phases[r.phase] || r.phase)}</td><td>${s(r.unit)}</td><td>${fmt(r.issued)} / ${fmt(r.n)}</td><td>${fmt(r.tasks)}</td><td>${fmt(r.classes)}</td><td><button class="link" data-read="${evidence.rows.indexOf(r)}" aria-label="导出${s(r.label)} ${s(r.phase)} 的记录">导出</button></td></tr>`,
      )
      .join("") || '<tr><td colspan="8">没有匹配的实验，请更换关键词。</td></tr>';
  attach(body, "read", (value) => {
    const r = evidence.rows[Number(value)];
    save("source-" + r.version + "-" + value, { record: r, seal: evidence.inputs[r.source] });
  });
}
function coverage(root: HTMLElement) {
  const cost = batch.cost;
  root.innerHTML = `<div class="x-row x-title"><div><h1>工程环境覆盖</h1><p>键盘与算力设施</p></div>
 <button class="button" id="save-scope">${icon("export", 16)} 导出汇总</button></div>
 ${metrics()}
 <section class="panel x-sheet" id="source-review"></section>
 <section class="panel x-sheet">
 <div class="x-head"><div><p class="eyebrow">第 31 轮 · 目录编译</p><h2>从原始声明到可执行任务</h2></div>${toggles("period", { all: "全部", ...phases }, phase, "实验分组")}</div>
 <div class="x-sources" aria-live="polite">${sourceChart()}</div></section>
 <div class="x-main">
 <section class="panel x-sheet"><div class="x-head"><div><p class="eyebrow">输入依赖</p><h2>不读题，固定方案能通过多少？</h2></div>${toggles("lane", families, lane, "固定方案研究对象")}</div>
 <div id="x-control" aria-live="polite">${supportChart()}</div></section>
 <section class="panel x-sheet"><p class="eyebrow">${cost.n} 次单项回填</p><h2>重建耗时中位数</h2>
 <div class="x-time">${[
   ["全量", cost.full.median_s],
   ["复用", cost.reuse.median_s],
 ]
   .map(
     ([n, t]) =>
       `<div><span>${n}</span><b>${fmt(t)} 秒</b>${bar(t, cost.full.median_s, n === "全量" ? "prior" : "")}</div>`,
   )
   .join("")}</div>
 <div class="x-row x-notes"><span>${cost.faster} / ${cost.n} 次更快</span><a class="link" href="#study/repeats">模型表现 ${icon("open", 14)}</a></div></section>
 </div>
 <section class="panel x-sheet">
 <div class="x-head"><h2>实验记录 <small data-count></small></h2>
 <label class="x-find">筛选 <input type="search" id="x-term" value="${s(term)}" aria-label="按实验名称、版本或分组筛选"></label></div>
 <div class="scroll x-log" tabindex="0" role="region" aria-label="历次实验记录"><table><thead><tr><th>版本</th><th>能力</th><th>分组</th><th>单位</th><th>可出题</th><th>任务</th><th>决策类</th><th>记录</th></tr></thead><tbody data-rows></tbody></table></div>
 </section>`;
  tracePanel(get("#source-review", root));
  function press(name: string, active: string) {
    all("[data-" + name + "]", root).forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset[name] === active)),
    );
  }
  attach(root, "period", (v) => {
    phase = v;
    press("period", v);
    get(".x-sources", root).innerHTML = sourceChart();
  });
  attach(root, "lane", (v) => {
    lane = v;
    press("lane", lane);
    get("#x-control", root).innerHTML = supportChart();
  });
  get<HTMLInputElement>("#x-term", root).oninput = (e) => {
    term = (e.target as HTMLInputElement).value.trim().toLowerCase();
    historyTable(root);
  };
  get("#save-scope", root).onclick = () =>
    save("coverage", {
      format: evidence.format,
      origins: evidence.origin.initial,
      counts: evidence.rows,
      compiled: evidence.catalogues,
      portAssignments: evidence.planes,
      automaticRouting: evidence.dispatch,
      scopedCapacity: evidence.conditions,
      modelChoices: evidence.conditional,
      materialCompilation: evidence.directories,
      publication: evidence.editions,
      requestedScopes: evidence.requests,
      inputs: evidence.inputs,
      run_count: evidence.trials.invocations,
      pending: evidence.pending,
    });
  historyTable(root);
}
const phrase: Record<string, string> = {
  request: "请求变化",
  response: "相同请求，回复不同",
  finish: "结束方式变化",
  decoder: "动作解析差异",
  candidate: "提交方案不同",
  judgement: "判分差异",
  feedback: "反馈差异",
  length: "轮数不同",
  none: "动作链一致",
};
function attempts(root: HTMLElement) {
  const heads: Record<string, Row> = records[group];
  if (!Object.hasOwn(heads, subject)) {
    subject =
      Object.keys(heads).find(
        (k) =>
          new Set(Object.values<Row>(heads[k].arms[arm].history).map((h) => h.record.status)).size >
          1,
      ) || Object.keys(heads)[0];
  }
  const row = heads[subject].arms[arm];
  const labels: Record<string, string> = { a: "第一次", b: "第二次", c: "第三次" };
  const domain = model.groups[group],
    score = domain.arms[arm];
  root.innerHTML = `<div class="x-head"><div><h2>${s(samples[group])}</h2><p class="caption">三次都通过 ${score.passed.all} / ${domain.tasks} · 至少一次通过 ${score.passed.any} / ${domain.tasks}</p></div>
 <label class="x-find">题目 <select id="x-question">${options(Object.fromEntries(Object.keys(heads).map((k, i) => [k, `${i + 1} · ${k}`])), subject)}</select></label></div>
 <div class="x-attempts">${Object.entries<Row>(row.history)
   .map(([id, run]) => {
     const outcome = run.record;
     return `<section><div class="x-row"><h3>${labels[id]}</h3><span class="x-used ${outcome.status}">${statusName(outcome.status)}${outcome.rewards.at_bound ? " · 最优" : ""}</span></div>
    <ol>${run.steps.map((t: Row, i: number) => `<li><span>第 ${i + 1} 轮</span>${!t.decoder.accepted ? "协议错误" : t.candidate && run.chosen === i + 1 ? statusName(outcome.status) : "未通过"}${t.finish === "length" ? " · 截断" : ""}</li>`).join("")}</ol>
    <p class="caption">输入 ${fmt(run.tokens[0])} · 输出 ${fmt(run.tokens[1])} token</p>
    <details><summary>判分与轨迹摘要</summary>${hashRow("硬判", outcome.decision)}${hashRow("品质", outcome.merit)}${run.steps.map((t: Row, i: number) => hashRow(`第 ${i + 1} 轮请求`, t.request) + hashRow(`第 ${i + 1} 轮回复`, t.response)).join("")}</details></section>`;
   })
   .join("")}</div>
 <div class="x-changes">${Object.entries<Row>(row.pairs)
   .map(
     ([k, r]) =>
       `<span>${labels[k[0]]}与${labels[k[1]]} · <strong>${r.at ? "第 " + r.at + " 轮 · " : ""}${s(phrase[r.event] || r.event)}</strong></span>`,
   )
   .join("")}</div>
 <button class="button" id="x-chain">${icon("export", 16)} 导出三次裁决</button>`;
  get<HTMLSelectElement>("#x-question", root).onchange = (e) => {
    subject = (e.target as HTMLSelectElement).value;
    attempts(root);
    get("#x-question", root).focus({ preventScroll: true });
  };
  get("#x-chain", root).onclick = () =>
    save("repeat-" + subject, {
      group,
      subject,
      mode: arm,
      history: row,
      controls: heads[subject].controls,
      receipt: evidence.inputs["transfer-30/repeatability.json"],
    });
}
function hashRow(label: string, value: string) {
  return `<p class="x-hash"><b>${s(label)}</b><code>${s(value)}</code></p>`;
}
function repeat(root: HTMLElement) {
  const info = model.summary,
    scores = info.arms[arm];
  root.innerHTML = `<div class="x-row x-title"><div><h1>同一题，三次作答</h1><p>Qwen4-35B-A3B-oQ8e · 温度 0 · 每次最多三轮</p></div>${toggles("arm", channels, arm, "提交方式")}</div>
 <div class="x-statrow">${[
   ["三次都通过", scores.passed.all],
   ["至少一次通过", scores.passed.any],
   ["合格状态改变", scores.passed.changed],
   ["固定方案通过", info.controls.constant],
 ]
   .map(
     ([label, n]) => `<div><span>${label}</span><b>${n} <small>/ ${info.tasks}</small></b></div>`,
   )
   .join("")}</div>
 <section class="panel x-sheet"><div class="x-head"><h2>五类任务的通过数</h2><span>${scores.divergence.response} / ${scores.pairs} 对先出现回复差异</span></div>
 <div class="x-replay-choice">${Object.entries(samples)
   .map(([k, label]) => {
     const d = model.groups[k];
     const stats = d.arms[arm];
     return `<button class="x-domain" data-scope="${k}" aria-pressed="${k === group}"><strong>${label}</strong>${Object.entries<Row>(
       stats.rounds,
     )
       .map(
         ([r, entry], i) =>
           `<span class="x-measure"><span>第 ${i + 1} 次</span>${bar(entry.passed, d.tasks, "round-" + r)}<b>${entry.passed}/${d.tasks}</b></span>`,
       )
       .join("")}</button>`;
   })
   .join("")}</div></section>
 <section class="panel x-sheet" id="x-trace"></section>`;
  const show = () => attempts(get("#x-trace", root));
  show();
  attach(root, "arm", (v) => {
    arm = v;
    repeat(root);
    get('[data-arm="' + arm + '"]', root).focus({ preventScroll: true });
  });
  attach(root, "scope", (v) => {
    group = v;
    all("[data-scope]", root).forEach((el) =>
      el.setAttribute("aria-pressed", String(el.dataset.scope === v)),
    );
    show();
  });
}
function runs(root: HTMLElement) {
  const data = evidence.trials;
  const versions = Array.from(new Set<string>(data.series.map((v: Row) => String(v.version))));
  root.innerHTML = `<div class="x-row x-title"><div><h1>Harbor 隔离运行</h1><p>${fmt(data.invocations)} 次运行 · ${data.series.length} 个分组${data.pending.length ? " · " + data.pending.length + " 份回放待归档" : ""}</p></div>
 <label class="x-find">版本<select id="x-run-filter">${options({ all: "全部", ...Object.fromEntries(versions.map((v) => [v, "第 " + v + " 轮"])) }, filter)}</select></label></div>
 <section class="panel x-sheet"><div class="x-head"><h2>各组通过数</h2><span id="x-total" aria-live="polite"></span></div>
 <div class="scroll x-log" tabindex="0" role="region" aria-label="模型与对照提交结果"><table><thead><tr><th>版本</th><th>分组</th><th>题数</th><th>参考</th><th>空提交</th><th>常量或复用</th><th>直接设计</th><th>隔离程序</th><th>运行</th><th>记录</th></tr></thead><tbody id="x-runs"></tbody></table></div></section>`;
  function render() {
    const rows: Row[] = data.series.filter(
      (r: Row) => filter === "all" || String(r.version) === filter,
    );
    const n = rows.reduce((v, r) => v + r.trials, 0);
    get("#x-total", root).textContent = fmt(n) + " 次 · " + pct(n, data.invocations);
    const list = get("#x-runs", root);
    list.innerHTML = rows
      .map(
        (
          r,
        ) => `<tr><td>${r.version}</td><th scope="row">${s(r.group)}<small>${s(r.receipt.split("/").slice(1, -1).join("/"))}</small></th><td>${r.count}</td>
    ${["oracle", "nop", r.roles.constant ? "constant" : "reuse", "direct", "program"].map((key) => `<td>${r.roles[key]?.passed ?? "—"}</td>`).join("")}<td>${r.trials}</td>
    <td><button class="link" data-receipt="${data.series.indexOf(r)}" aria-label="导出第 ${r.version} 轮 ${s(r.group)}">导出</button></td></tr>`,
      )
      .join("");
    attach(list, "receipt", (v) => {
      const row = data.series[Number(v)];
      save("harbor-" + row.version + "-" + v, { ...row, seal: evidence.inputs[row.receipt] });
    });
  }
  render();
  get<HTMLSelectElement>("#x-run-filter", root).onchange = (e) => {
    filter = (e.target as HTMLSelectElement).value;
    render();
  };
}
export async function lab(node: HTMLElement, args: string[]) {
  const part = Object.hasOwn(paths, args[0]) ? args[0] : "coverage";

  node.innerHTML = `<div class="x-index"><nav aria-label="横向评估">${Object.entries(paths)
    .map(
      ([id, label]) =>
        `<a href="#study/${id}" ${id === part ? 'aria-current="location"' : ""}>${label}</a>`,
    )
    .join("")}</nav></div><div id="x-main" class="page x-lab"></div>`;
  const page = get("#x-main", node);
  document.title = paths[part] + " · TexSys";
  if (part === "history") {
    page.className = "";
    study(page);
    return;
  }
  if (part === "coverage") coverage(page);
  if (part === "lineage") traceBrowser(page, args.slice(1));
  if (part === "scenarios") scenarios(page, args.slice(1));
  if (part === "repeats") repeat(page);
  if (part === "replay") runs(page);
  if (part === "choices") await cases(page, args.slice(1));
}
