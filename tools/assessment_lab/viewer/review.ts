/** Blinded provenance and balanced display order, with no network or account identifier. */
import {
  s,
  fmt,
  subjects,
  allTasks,
  tasks,
  hero,
  get,
  all,
  download,
  getTask,
  type Row,
  outputError,
  outcome,
  rules,
  units,
  family,
  icon,
} from "./base";
import { drawDiagram, mapState, rowLabel, slot } from "./plot";

type Trial = { key: string; version: string; projection: "table" | "diagram"; pair: number };
type Block = { sequence: Trial[]; answers: Row[]; id: string; interrupted: boolean };
let block: Block | undefined;
const coin = () => crypto.getRandomValues(new Uint32Array(1))[0] / 4294967296;
const choice = <T>(xs: T[]) => xs[Math.floor(coin() * xs.length)];
function sample(): Block {
  const pairs: Trial[][] = [];
  const used = new Set<string>();
  const first = coin() < 0.5 ? "table" : "diagram";
  const initial = coin() < 0.5 ? 0 : 1;
  const batch = ["fixture", choice(["thermal", "transfer", "fabric"])];
  if (coin() < 0.5) batch.reverse();
  for (const [pair, k] of batch.entries()) {
    const partition: Record<string, string[]> = {};
    for (const key of allTasks) {
      const d = tasks[key],
        id = key.split("/")[0];
      if (d.family !== k || d.equivalent !== key || used.has(id) || !subjects[id].seal) continue;
      const cell = [d.observations, d.first.rule].join(" ");
      (partition[cell] ??= []).push(key);
    }
    const eligible = Object.values(partition).filter(
      (list) => new Set(list.map((x) => x.split("/")[0])).size > 1,
    );
    if (!eligible.length) throw Error("没有满足配对要求的任务");
    const list = choice(eligible),
      a = choice(list);
    const b = choice(list.filter((x) => x.split("/")[0] !== a.split("/")[0]));
    const version = initial === pair ? "initial" : "best";
    pairs.push(
      [a, b].map((key, i) => {
        used.add(key.split("/")[0]);
        return {
          key,
          version,
          pair,
          projection: i === pair ? first : first === "diagram" ? "table" : "diagram",
        };
      }),
    );
  }
  return {
    sequence: [pairs[0][0], pairs[1][0], pairs[0][1], pairs[1][1]],
    answers: [],
    id: crypto.randomUUID(),
    interrupted: false,
  };
}
const rating = (field: string, label: string, negative: string, positive: string) =>
  `<fieldset><legend>${label}</legend><div class="rating"><span>${negative}</span>${[1, 2, 3, 4, 5].map((n) => `<label><input type="radio" name="${field}" value="${n}" required><span>${n}</span></label>`).join("")}<span>${positive}</span></div></fieldset>`;
const link = (id: string, txt: string) =>
  `<button class="button primary" id="${id}">${txt} ${icon("open", 15)}</button>`;
const setup = (root: HTMLElement) => {
  root.innerHTML = `<div class="page critique">${hero("人工评阅", "工程交付的可读性", "从键盘和设施资料各抽两题。每次阅读一份记录，查找判据并核对原件。")}
 <section class="panel section-pad intro"><h2>四份记录，两种查阅方式</h2>
 <ol><li>按题目给出的对象与工况，在记录里查出有符号的余量。</li>
 <li>填写该项结果和原件指纹的最后六位，分别评价查找难度与版面观感。</li>
 <li>完成后可查看逐题结果并导出评阅记录。题目顺序随机，过程中隐藏方案来源。</li></ol>
 <p class="caption">记录答题用时、是否中断、设备视口、答案和评分。数据只保留在当前页面，关闭后清除。开始后可随时退出。</p>
 <div class="buttons">${link("begin", "开始评阅")}</div></section></div>`;
};
function finish(root: HTMLElement, run: Block) {
  const rows = run.answers;
  const n = rows.filter((a) => a.ok).length;
  root.innerHTML = `<div class="page critique">${hero("本次评阅", "完成 4 题，完整答对 " + n + " 题", "工程数值、结论和原件指纹分别复核。阅读感受保留原始评分。")}
 <section class="panel section-pad"><div class="scroll" tabindex="0" role="region" aria-label="逐题复核"><table><thead><tr><th>资料</th><th>方式</th><th>答题用时</th><th>余量 · 作答 / 记录</th><th>判定</th><th>指纹</th><th>易查</th><th>观感</th></tr></thead>
 <tbody>${rows
   .map(
     (
       a: Row,
     ) => `<tr><th><a class="link" href="#library/${s(a.key)}/${a.version}">${s(a.key)} ${icon("open", 14)}</a></th><td>${a.projection === "diagram" ? "图表" : "明细"}</td>
 <td>${fmt(a.elapsedMs / 1000, 1)} s ${a.interrupted ? "· 有中断" : ""}</td><td>${fmt(a.answer.margin)} / ${fmt(a.expected.margin)}</td>
 <td>${a.answer.status === a.expected.status ? "相符" : "错误"}</td><td>${a.answer.seal === a.expected.seal ? "相符" : "错误"}</td><td>${a.answer.find}</td><td>${a.answer.look}</td></tr>`,
   )
   .join("")}</tbody></table></div>
 <div class="buttons">${link("save-review", "导出记录")}<button id="again" class="button">重新抽题</button></div>
 <p class="caption">导出的 JSON 包含抽样顺序、原始答案与复算依据。四题只描述本次查阅过程。</p></section></div>`;
  get("#save-review", root).onclick = () =>
    download(
      JSON.stringify({ format: "texsys.reader/1", session: run.id, records: rows }, null, 2) + "\n",
      "review-" + run.id.slice(0, 8) + ".json",
      "application/json",
    );
}
export function review(root: HTMLElement) {
  let active = false,
    hidden = false;
  const visibility = () => {
    if (document.hidden && active) hidden = true;
  };
  document.addEventListener("visibilitychange", visibility);
  const reset = () => {
    active = false;
    block = undefined;
    void current();
  };
  async function current() {
    if (!root.isConnected) return;
    if (!block) {
      setup(root);
      get("#begin", root).onclick = () => {
        try {
          block = sample();
          void current();
        } catch (e) {
          outputError(root, e);
        }
      };
      return;
    }
    const b = block;
    const i = b.answers.length;
    if (i === b.sequence.length) {
      active = false;
      finish(root, b);
      get("#again", root).onclick = reset;
      return;
    }
    const { key, version, projection, pair } = b.sequence[i];
    active = false;
    try {
      const { data } = await getTask(key);
      if (!root.isConnected || block !== b) return;
      const seal = subjects[key.split("/")[0]].seal;
      const rows: Row[] = data.assessments[version].checks;
      const targetRule = tasks[key].first.rule;
      const select = rows.flatMap((r, j) =>
        r.rule === targetRule && (version !== "initial" || r.status === "fail") ? [j] : [],
      );
      if (!select.length) throw Error("配对记录缺少目标判据");
      const which = select[Math.floor(select.length / 2)],
        item = rows[which];
      const candidate =
        projection === "diagram"
          ? drawDiagram(data, version, mapState(item, data) ?? "0", -1)
          : undefined;
      const diagram = candidate
        ? `<section class="diagram-example"><h3>${s(candidate.title)}</h3>${candidate.content}<p class="caption">${s(candidate.note)}</p></section>`
        : "";
      const numbers = rows
        .map(
          (r: Row, j: number) =>
            `<tr data-reading="${j}"><th>${slot(j)} · ${s(rules[r.rule])}</th><td>${rowLabel(r)}</td><td><span class="column-tag">实算 </span>${fmt(r.value)}</td><td><span class="column-tag">上限 </span>${fmt(r.limit)}</td><td><span class="column-tag">余量 </span>${fmt(r.margin)}</td><td>${s(units[r.unit])}</td><td>${outcome(r.status)}</td></tr>`,
        )
        .join("");
      root.innerHTML = `<div class="page critique">
   <div class="panel-header"><div><p class="kicker">评阅 ${i + 1} / ${b.sequence.length}</p><h1>${s(family[data.family][0])}</h1></div><button class="button" id="exit">退出评阅</button></div>
   <div class="reader"><section class="panel section-pad">
    ${diagram}
    <div class="scroll" tabindex="0" role="region" aria-label="工程判据"><table class="dense"><thead><tr><th>判据</th><th>对象与工况</th><th>实算</th><th>上限</th><th>余量</th><th>单位</th><th>结果</th></tr></thead><tbody>${numbers}</tbody></table></div>
    <div class="seal"><span>原件指纹</span><code>${s(seal)}</code></div>
    <div class="seal"><span>任务指纹</span><code>${s(data.contract.digest)}</code></div></section>
   <form class="panel section-pad" autocomplete="off">
   <h2>${s(rules[item.rule])}</h2><p>${rowLabel(item)}</p>
   <label>余量 / ${s(units[item.unit])}<input name="margin" type="number" step="any" required></label>
   <label>此项判定<select required name="status"><option value="">请选择</option><option value="pass">通过</option><option value="fail">未通过</option></select></label>
   <label>原件指纹末六位<input name="seal" type="text" maxlength="6" pattern="[A-Fa-f0-9]{6}" title="请输入六位十六进制字符" required></label>
   ${rating("find", "查找信息", "难", "易")}${rating("look", "版面观感", "差", "好")}
   <button class="button primary" type="submit">${i === 3 ? "完成评阅" : "提交并继续"} ${icon("open", 15)}</button>
   </form></div></div>`;
      for (const n of all<HTMLElement>("[data-focus]", root)) {
        n.addEventListener("click", () => {
          const row = get("[data-reading='" + n.dataset.focus + "']", root);
          if (!row) return;
          all("[data-reading]", root).forEach((x) => x.classList.toggle("selected", x === row));
          row.scrollIntoView({ block: "center" });
        });
      }
      const form = get<HTMLFormElement>("form", root);
      get("#exit", root).onclick = () => {
        if (!b.answers.length || confirm("退出将清除本次评阅。继续退出吗？")) reset();
      };
      window.scrollTo(0, 0);
      const at = performance.now();
      active = true;
      hidden = document.hidden;
      form.onsubmit = (e) => {
        e.preventDefault();
        if (!active) return;
        active = false;
        const record = new FormData(form);
        const answer = {
          margin: Number(record.get("margin")),
          seal: String(record.get("seal")).toLowerCase(),
          status: String(record.get("status")),
          find: Number(record.get("find")),
          look: Number(record.get("look")),
        };
        const expected = { margin: item.margin, status: item.status, seal: seal.slice(-6) };
        const ok =
          answer.margin === expected.margin &&
          expected.status === answer.status &&
          expected.seal === answer.seal;
        b.answers.push({
          key,
          version,
          projection,
          pair,
          index: i,
          condition: which,
          task: tasks[key].contract,
          archive: tasks[key].archive,
          elapsedMs: Math.round(performance.now() - at),
          viewport: [innerWidth, innerHeight],
          interrupted: hidden || b.interrupted,
          answer,
          expected,
          ok,
        });
        b.interrupted = false;
        void current();
      };
    } catch (e) {
      outputError(root, e);
    }
  }
  void current();
  return () => {
    if (block && active) block.interrupted = true;
    active = false;
    document.removeEventListener("visibilitychange", visibility);
  };
}
