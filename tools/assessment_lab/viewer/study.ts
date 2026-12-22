import {
  type Row,
  allKeys,
  subjects,
  tasks,
  codeGroup,
  tally,
  book,
  matrix,
  logs,
  s,
  fmt,
  pct,
  icon,
  jump,
  descriptions,
  get,
  attach,
  toggles,
  hero,
} from "./base";

export const batches: Record<string, string> = {
  launch: "首批 40 份",
  K: "首批键盘",
  A: "首批计算系统",
  R: "首批设施设计",
  firmware: "键盘固件",
  boards: "原生电路板",
  compute: "计算站点",
  facility: "设施与系统设计",
  training: "训练配置",
  fresh: "第六轮留出",
};
const unions: Record<string, string[]> = {
  launch: ["A", "K", "R"],
  firmware: ["K", "Y", "Z", "W"],
  boards: ["M", "N"],
  compute: ["A", "X", "B", "C", "U", "D"],
  facility: ["R", "P", "H", "J"],
  training: ["V51", "V60", "V61"],
  fresh: ["N", "V60", "V61"],
};
export const included = (key: string, cohort: string) =>
  !cohort || cohort === "all" || (unions[cohort] ?? [cohort]).includes(codeGroup(key));
const headers: Record<string, string> = {
  firmware: "固件声明",
  boards: "原生电路板",
  compute: "计算系统资料",
  facility: "设施设计资料",
  training: "训练配置清单",
};
const counts = (group: string) => {
  const subset = allKeys.filter((k) => included(k, group));
  const ready = subset.filter((k) => subjects[k].disposition === "verified");
  const raw = ready.flatMap((k) => subjects[k].tasks.map((kind: string) => k + "/" + kind));
  return {
    n: subset.length,
    ready: ready.length,
    classes: tally(raw),
    raw: raw.length,
    new: raw.filter((k) => tasks[k].equivalent === k).length,
    subset,
  };
};
const metrics: Record<string, any> = Object.fromEntries(
  ["all", "launch", "fresh", ...Object.keys(headers), ...Object.keys(logs.groups)].map((k) => [
    k,
    counts(k),
  ]),
);
const integer = (v: number, label: string) =>
  `<span class="stat-value">${fmt(v)}</span><span class="stat-label">${s(label)}</span>`;
const insight = (heading: string, body: string, link = "") =>
  `<div class="insight"><h3>${s(heading)}</h3><p>${s(body)}</p>${link}</div>`;

function receipt() {
  const t = metrics.all;
  return `<div class="metrics">
 <a href="#catalog/all">${integer(t.n, "资料入口")}<small>${Object.keys(logs.groups).length} 个取样组</small></a>
 <a href="#catalog/all/verified">${integer(t.ready, "可出题资料")}<small>转化率 ${pct(t.ready, t.n)}</small></a>
 <a href="#catalog/all/verified">${integer(t.raw, "任务实例")}<small>${Object.keys(book.dictionary.families).length} 个任务家族</small></a>
 <a href="#catalog/all/new">${integer(t.classes, "独立问题类")}<small>合并 ${fmt(t.raw - t.classes)} 个等价实例</small></a>
 </div>`;
}
function tileMap(keys: string[], group: string) {
  const list = [...keys].sort((a, b) => a.localeCompare(b));
  return `<div class="dotmap" role="group" aria-label="${s(descriptions[group])}">${list
    .map((k) => {
      const task = subjects[k];
      const label = k + " " + task.label;
      return `<a href="#library/${k}" class="cell ${s(task.disposition)}" data-tile="${k}" aria-label="${s(label)}"><span>${s(k)}</span></a>`;
    })
    .join("")}</div>`;
}
function firstBatch() {
  return `<section class="panel founding"><div class="panel-header"><div><p class="kicker">最初的横向检验</p><h2>20 款键盘与两组工程资料</h2></div>${jump("catalog/launch", "浏览首批")}</div>
 <div class="keyline"><span class="dot ready"></span>可出题<span class="dot idle"></span>未出题</div>
 ${["K", "A", "R"]
   .map((g, i) => {
     const m = metrics[g];
     return `<div class="pilot"><div class="pilot-label"><strong>${["键盘布局", "计算系统", "设施设计"][i]}</strong><span>${m.ready} / ${m.n}</span></div>${tileMap(m.subset, g)}</div>`;
   })
   .join("")}
 <div id="tileinfo" class="caption">选择编号查看对应原件、任务或阻塞原因</div>
 <div class="matrix-note">两组工程资料分别计数。公开计算系统、厂商参考设计与已建成机房的证据深度不同。</div></section>`;
}
function expansion() {
  return `<section class="panel yield"><div class="panel-header"><div><p class="kicker">来源与转化</p><h2>哪些资料可以自动出题</h2></div></div>
 <div class="yield-head"><span>来源</span><span>可出题 / 资料</span><span>转化率</span><span>任务</span><span>类数</span></div>
 ${Object.entries(headers)
   .map(([id, label]) => {
     const m = metrics[id];
     return `<a href="#catalog/${id}" class="yield-row">
  <span>${s(label)}${icon("right", 14)}</span>
  <span class="bar-column"><span class="barplot"><i style="width:${pct(m.ready, m.n)}"></i></span><span><b>${m.ready}</b> / ${m.n}</span></span>
  <span>${pct(m.ready, m.n)}</span><span>${m.raw}</span><span>${m.classes}</span>
 </a>`;
   })
   .join("")}
 <p class="caption">类数按来源内部去重。不同来源可能指向同一设计问题，跨来源总数单独计算。</p></section>`;
}
function increment() {
  const fresh = metrics.fresh;
  const v = logs.v6;
  const n = metrics.N;
  const cohorts = ["M", "N", "V51", "V60", "V61"];
  return `<section class="panel full section-pad"><div class="panel-header"><div><p class="kicker">第六轮 · 新来源的边际收益</p><h2>${v.raw} 个实例，新增 ${v.distinct} 类问题</h2></div>${jump("catalog/fresh/new", "查看留出新增")}</div>
 <div class="duo"><div>
 <div class="bar-legend"><span class="dot ready"></span>新增问题类 <span class="dot idle"></span>已有或重复的实例</div>
 ${cohorts
   .map((id) => {
     const g = logs.groups[id];
     return `<a class="gain" href="#catalog/${id}"><span>${s(descriptions[id])}</span><span class="rail"><i style="width:${pct(g.raw, Math.max(...cohorts.map((k) => logs.groups[k].raw)))}"><b style="width:${pct(g.first, g.raw)}"></b></i></span><span><strong>${g.first}</strong> / ${g.raw}</span></a>`;
   })
   .join("")}</div><div>
 ${insight("留出批次共新增 " + fresh.new + " 类", "原生板的 " + n.raw + " 个实例带来 " + n.new + " 个新类。同期两批训练配置合计 " + (fresh.raw - n.raw) + " 个实例，只新增 " + (fresh.new - n.new) + " 类。")}
 ${insight("为什么不按实例数排名", "不同产品可能需要同一套解法。对接点图与测点图进行同构比较，对数量任务比较约束与库存，保持每个来源可追溯。")}
 </div></div></section>`;
}
function spending() {
  return `<section class="panel full section-pad"><div class="panel-header"><div><p class="kicker">边际处理时间</p><h2>从已取得资料到可执行任务</h2></div></div><div class="scroll" tabindex="0" role="region" aria-label="分组处理时间">
 <table class="dense"><thead><tr><th>分组</th><th>资料</th><th>可出题</th><th>实例</th><th>类数</th><th>中位时间</th><th>第 95 百分位</th><th>求解中位</th><th>质检中位</th></tr></thead><tbody>
 ${[
   "K",
   "A",
   "R",
   "Y",
   "Z",
   "W",
   "X",
   "U",
   "P",
   "B",
   "C",
   "H",
   "D",
   "J",
   "M",
   "N",
   "V51",
   "V60",
   "V61",
 ]
   .map((k) => {
     const row = logs.groups[k];
     const m = metrics[k];
     const time = (q: number) => (q === undefined ? "未记录" : fmt(q, 3) + " ms");
     return `<tr><th><a class="source-link" href="#catalog/${k}">${s(k + " · " + descriptions[k])}</a></th><td>${m.n}</td><td>${m.ready}</td><td>${m.raw}</td><td>${m.classes}</td><td>${time(row.time?.median)}</td><td>${time(row.time?.p95)}</td><td>${time(row.solve?.median)}</td><td>${time(row.qa?.median)}</td></tr>`;
   })
   .join("")}</tbody></table></div>
 <p class="caption">单条用时含没有出题的记录，分阶段按有计时的行计算。板文件的原生读取与 DRC 另计，M、N 组中位分别为 ${fmt(logs.groups.M.native.median)} 秒和 ${fmt(logs.groups.N.native.median)} 秒。资料搜集、环境安装和专家复核工时未并入。</p></section>`;
}
function modelling() {
  const t = logs.interfaces;
  const keys = ["primary", "diagnostics", "holdout"];
  return `<section class="panel full section-pad"><div class="panel-header"><div><p class="kicker">${s(t.model)} · 同题对照</p><h2>独立求解与程序复用</h2></div></div>
 <div class="scroll" tabindex="0" role="region" aria-label="实模评估比较"><table><thead><tr><th>任务层</th><th>直接提交</th><th>现场编程</th><th>编程转好 / 转差</th><th>复用旧程序</th><th>复用达到下界</th></tr></thead><tbody>
 ${keys
   .map((k, i) => {
     const v = t.metrics[k];
     return `<tr><th>${["主任务", "故障诊断", "其中的留出题"][i]}</th><td>${v.direct.passed} / ${v.tasks}</td><td>${v.program.passed} / ${v.tasks}</td><td>+${v.paired["0→1"] ?? 0} −${v.paired["1→0"] ?? 0}</td><td>${v.reuse.passed} / ${v.tasks}</td><td>${v.reuse.optimal} / ${v.tasks}</td></tr>`;
   })
   .join("")}
 </tbody></table></div><p class="caption">每题至多三轮，每轮 3,072 个输出词元，温度为零。增减分别列出从失败转为通过、从通过转为失败的题数。复用组冻结第四轮每个家族首个通过的程序，未重新调用模型。</p>
 <div class="triplet">${insight("诊断题的行动失败", "30 次编程行动里有 " + t.metrics.diagnostics.program.protocol + " 次未形成可判方案，最终 " + t.metrics.diagnostics.program.counts.no_action + " 类没有提交。与算法能否迁移分开考察。")}
 ${insight("失败集中在端口分离", "旧程序在 " + logs.v6.raw + " 个实例里失败 " + t.algorithms.unmerged.outcomes.fail + " 次，只涉及 " + Object.keys(t.failed).length + " 个问题类。", jump("library/V51029/fabric/program", "查看失败设计"))}
 ${insight("输入顺序会改变设计", "上一轮 " + logs.ordering.fixture.n + " 个接点问题中，等价换序使 " + logs.ordering.fixture.changed_feasibility + " 个问题的通过状态发生变化。诊断题中 " + logs.ordering.diagnose.changed_cost_if_always_pass + " 类出现目标值变化。")}
 </div></section>`;
}
function checks() {
  const d = logs.delivery;
  const n = logs.native;
  const x = logs.structured;
  return `<section class="panel full section-pad"><div class="panel-header"><div><p class="kicker">独立证据</p><h2>接入与交付复核</h2></div>${jump("matrix", "查看成熟度矩阵")}</div>
 <div class="triplet">${insight("接点回读", "用 IPC-2581 铜层焊盘关系重建接点，" + n.matched + " / " + n.accepted + " 条一致。同一份板图的两种读法，尚缺实物通断测量。", jump("library/N05/fixture", "查看板级任务"))}
 ${insight("设备声明", "可用的 " + x.usable + " 份训练配置中，" + x.observations + " 份有硬件日志，型号和数量全部严格一致的为 " + x.verifiedFullNames + " 份。", jump("library/V60009", "查看作用域冲突"))}
 ${insight("文件互证", "清单和校核表双向核对 " + fmt(d.links) + " 条关联。对 " + d.adversarial + " 组删行、篡改和旧图替换重新核算，错误放行 " + d.false_admissions + " 组。", jump("library/R10/thermal/best/calc", "查看计算书"))}</div></section>`;
}
let tab = "reach";
export function study(root: HTMLElement) {
  root.innerHTML = `<div class="page">${hero("横向迁移实验", "从工业资料到可执行任务", "按来源核对覆盖率，按等价类衡量新增问题。", `<a class="button primary" href="#library/R01/transfer">打开工程复核 ${icon("open")}</a>`)}
 ${receipt()}
 <div class="tabs-top">${toggles("section", { reach: "覆盖与新增", model: "模型与验证", cost: "处理成本" }, tab, "实验内容")}</div><div id="analysis" class="study-grid"></div></div>`;
  const write = () => {
    get("#analysis").innerHTML =
      tab === "reach"
        ? firstBatch() + expansion() + increment()
        : tab === "model"
          ? modelling() + checks()
          : spending();
    for (const a of root.querySelectorAll<HTMLAnchorElement>("[data-tile]")) {
      const detail = () => {
        const k = a.dataset.tile!;
        const m = subjects[k];
        get("#tileinfo").textContent =
          k +
          " " +
          m.label +
          " · " +
          (m.tasks.length ? m.tasks.length + " 个任务" : book.tasks[k] ? "可出题" : "未出题");
      };
      a.onpointerenter = detail;
      a.onfocus = detail;
    }
  };
  attach(root, "section", (v, b) => {
    tab = v;
    b.parentElement!.querySelectorAll("button").forEach((n) =>
      n.setAttribute("aria-pressed", String(n === b)),
    );
    write();
  });
  write();
}
export function auditMatrix(root: HTMLElement) {
  const cells = matrix.topics;
  let picked = 0;
  const colors = matrix.levels
    .map((desc: string, i: number) => `<span><i class="lv l${i}">${i}</i>${s(desc)}</span>`)
    .join("");
  root.innerHTML = `<div class="page">${hero("能力审计", "工程成熟度矩阵", "按可复核的最深子问题定级，十项维度独立判断。选择科目查看证据、缺口与下一项试验。")}
 <div class="scale">${colors}</div>
 <section class="matrix-layout"><div class="panel scroll" tabindex="0" role="region" aria-label="各科目成熟度"><table class="levels"><thead><tr><th>科目</th><th>等级</th>${matrix.axes.map((a: string) => `<th>${s(a)}</th>`).join("")}</tr></thead><tbody>
 ${cells
   .map(
     (
       r: Row,
       i: number,
     ) => `${!i || cells[i - 1].domain !== r.domain ? `<tr class="domain"><th colspan="12">${r.domain === "aidc" ? "智算中心" : "机械键盘"}</th></tr>` : ""}
 <tr data-topic="${i}"><th><button data-row="${i}" aria-pressed="${i === 0}">${s(r.subject)}</button></th><td>L${r.grade}</td>${r.scores.map((v: number) => `<td><span class="lv l${v}">${v}</span></td>`).join("")}</tr>`,
   )
   .join("")}
 </tbody></table></div><div id="matrixDetail" class="panel detail" aria-live="polite"></div></section></div>`;
  const detail = () => {
    const r = cells[picked];
    get("#matrixDetail").innerHTML =
      `<div class="kicker">${s(r.id)} / L${r.grade}</div><h2>${s(r.subject)}</h2>
 ${insight("已有依据", r.covered)}${insight("证据缺口", r.gap)}${insight("下一项试验", r.next)}
 <h3>仓库依据</h3>${r.refs.map((k: string) => `<code>${s(k)}</code>`).join("")}`;
  };
  attach(root, "topic", (v, b) => {
    picked = Number(v);
    root
      .querySelectorAll("[data-row]")
      .forEach((n) => n.setAttribute("aria-pressed", String(n.getAttribute("data-row") === v)));
    detail();
    if (b.parentElement && window.innerWidth < 1000)
      get("#matrixDetail").scrollIntoView({ block: "start" });
  });
  detail();
}
