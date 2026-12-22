/** Render only immutable evaluator decisions. No client-side eligibility calculations. */
import { gunzipSync } from "fflate";
import {
  get,
  all,
  icon,
  fmt,
  pct,
  s,
  read,
  unpack,
  unwrap,
  digest,
  options,
  download,
  outcome,
  sourceLink,
  catalogueReceipt,
  evidence,
  type Row,
} from "./base";
const phases: Record<string, string> = {
  all: "所有组别",
  dev: "开发组",
  first: "首次留出",
  second: "独立复验",
};
const kinds: Record<string, string> = {
  facility: "算力设施",
  device: "设备",
  rack: "机架",
  keyboard: "键盘",
  all: "全部声明",
};
const scope: Record<string, string> = {
  ready: "可出题",
  one: "每个决策类",
  new: "新增决策类",
  miss: "固定方案失败",
  blocked: "未决",
  all: "全部状态",
};
const states: Record<string, string> = {
  reference: "最低成本",
  alternative: "较高成本",
  uniform: "固定方案",
  initial: "初始状态",
};
const negatives: Record<string, string> = {
  ignore_address: "忽略地址总数",
  ignore_channels: "忽略总输入数",
  ignore_local: "通道跨侧挪用",
  ignore_restricted: "忽略专用地址",
  ignore_window: "超出时钟窗口",
  no_guard: "未留控制时钟",
  minimum_layout: "只按最少键数备料",
  front_only: "忽略背面占用",
  ignore_extension: "扩容数量未达标",
  ignore_initial: "首期数量未达标",
  ignore_position: "忽略安装位载荷",
  ignore_rating: "忽略机架额定值",
  ignore_service: "忽略单柜退出",
  ignore_space: "超出可安装空间",
  omit_tare: "漏算柜体自重",
  truncate_half: "忽略半个机架单位",
};
const reasons: Record<string, string> = {
  nonpositive_u_height: "缺少正的机架占用高度",
  missing_weight: "缺少设备质量",
  no_feasible_plan: "当前工况无可行方案",
  incomplete_or_ambiguous_peer: "关联声明不完整",
  conflicting_declarations: "同型号声明冲突",
  noncanonical_number: "数值表示不明确",
  missing_max_weight: "缺少机架额定质量",
  no_positive_payload: "机架没有正的可用载荷",
  yaml_divergence: "两个 YAML 读取结果不同",
  alternative_or_missing_Features: "一体与分体结构未确定",
};
const why: Record<string, string> = {
  initial: "首期装入",
  extension: "扩容装入",
  service: "单柜退出后可用",
  space: "机位占用",
  rating: "机架额定质量",
  position: "安装位总质量",
  channels: "输入通道",
  local: "本侧通道",
  address: "可用地址",
  restricted: "专用地址",
  window: "时钟窗口",
};
const units: Record<string, string> = {
  item: "台",
  address: "个",
  channel: "路",
  tick: "周期",
  half_U: "U",
  g: "kg",
};
let cache: Promise<Row> | undefined;
async function load() {
  const body = gunzipSync(unpack(unwrap("catalogue")));
  if ((await digest(body)) !== catalogueReceipt.digest) throw Error("投影文件不符");
  const data = read(body);
  if (
    data.policy !== catalogueReceipt.policy ||
    data.format !== catalogueReceipt.format ||
    data.policy !== evidence.inputs["transfer-31/method.json"] ||
    Object.keys(data.subjects).length !== data.counts.raw ||
    Object.keys(data.exercises).length !== data.counts.executable ||
    Object.keys(data.media).length !== data.counts.view_records
  )
    throw Error("资料缺失");
  return data;
}
function measure(value: number, unit: string) {
  const ratio = unit === "g" ? 1000 : unit === "half_U" ? 2 : 1;
  return fmt(value / ratio, 3) + " " + (units[unit] ?? unit);
}
function section(row: Row) {
  const [key, n] = row.id.split("/");
  const place =
    key === "service"
      ? n[0] + (n[1] === "1" ? " · 首期" : " · 扩容")
      : ["count", "max"].includes(n)
        ? ""
        : n;
  return [why[key] || key, place].filter(Boolean).join(" · ");
}
function ruleTable(rows: Row[]) {
  return `<div class="scroll x-checks" tabindex="0" role="region" aria-label="约束复算"><table><thead><tr><th>判据</th><th>计算结果</th><th>要求</th><th>裁决</th></tr></thead><tbody>${rows
    .map((r) => {
      const lower = r.minimum != null,
        upper = r.maximum != null;
      const spec =
        lower && upper && r.minimum === r.maximum
          ? "= " + measure(r.minimum, r.unit)
          : [
              lower ? "≥ " + measure(r.minimum, r.unit) : "",
              upper ? "≤ " + measure(r.maximum, r.unit) : "",
            ]
              .filter(Boolean)
              .join(" · ");
      return `<tr class="x-check-${s(r.status)}" data-fact="${s(r.id)}"><th scope="row">${s(section(r))}</th><td>${s(measure(r.value, r.unit))}</td><td>${s(spec)}</td><td>${outcome(r.status)}</td></tr>`;
    })
    .join("")}</tbody></table></div>`;
}
function track(r: Row, kind: string, model: Row, topScale: number) {
  const { height, top, first, size, rear, added, name } = r;
  const occupied = (first + added) * size;
  const pieces = Array.from({ length: first + added }, (_, i) => {
    const h = i * size;
    return `<i class="x-block ${i < first ? "x-installed" : "x-expand"}" style="bottom:${(h / topScale) * 100}%;height:${(size / topScale) * 100}%"></i>`;
  }).join("");
  const available = height - top - (model.through ? rear : 0);
  return `<button type="button" class="x-rack" data-location="${name}" aria-label="机架 ${name}，首期 ${first} 台，扩容 ${added} 台，${r.weight_left < 0 ? "超重" : "质量余量"} ${measure(Math.abs(r.weight_left), "g")}，${r.headroom < 0 ? "超高" : "高度余量"} ${measure(Math.abs(r.headroom), "half_U")}" aria-pressed="${kind === name}">
   <strong>${name} 柜</strong><span>${first} + ${added} 台</span>
   <span class="x-rack-slot" aria-hidden="true">
    <i class="x-reserve" style="bottom:${(100 * (height - top)) / topScale}%;height:${(100 * top) / topScale}%"></i>
    <i class="x-rear ${model.through ? "" : "behind"}" style="bottom:${(100 * Math.max(0, height - top - rear)) / topScale}%;height:${(100 * Math.max(0, Math.min(height - top, rear))) / topScale}%"></i>
    ${height < topScale ? `<i class="x-boundary" style="bottom:${(100 * height) / topScale}%"></i>` : ""}
    ${pieces}
    ${occupied > available ? `<i class="x-too-tall" style="bottom:${(100 * Math.max(0, available)) / topScale}%;height:${(100 * (occupied - Math.max(0, available))) / topScale}%"></i>` : ""}
   </span>
   <b class="x-mass ${r.weight_left < 0 ? "x-loss" : ""}">${measure(r.after_second, "g")}</b>
   <span class="x-free ${r.headroom < 0 ? "x-loss" : ""}">${r.headroom < 0 ? "超出" : "剩余"} ${measure(Math.abs(r.headroom), "half_U")}</span>
   ${r.weight_left < 0 ? `<span class="x-loss x-over">超重 ${measure(-r.weight_left, "g")}</span>` : ""}
   </button>`;
}
function racks(view: Row, spec: Row, focus: string) {
  const obs = spec.observation,
    d = obs.device;
  const scale = Math.max(
    ...view.racks.map((r: Row) => Math.max(r.height, (r.first + r.added) * r.size)),
  );
  return `<div class="x-row x-notes"><span>${obs.rack.height_u} U · ${d.through ? "前后贯通" : "前侧安装"}</span><span>每台 ${measure(d.parts_half_u, "half_U")} · ${measure(d.gross_g, "g")}</span></div>
 <div class="x-racks">${view.racks.map((r: Row) => track(r, focus, d, scale)).join("")}</div>
 <div class="x-key">${[
   ["installed", "首期"],
   ["expand", "扩容"],
   ["reserve", "顶部保留"],
   ["rear", "背面占用"],
 ]
   .map(([k, v]) => `<span><i class="x-${k}"></i>${v}</span>`)
   .join("")}</div>`;
}
function bus(view: Row, spec: Row, study: Row, focus: string) {
  const o = spec.observation;
  return `<div class="x-row x-notes"><span>${o.bodies === 2 ? "分体" : "一体"} · ${o.small === o.large ? fmt(o.large) : fmt(o.small) + " – " + fmt(o.large)} 键</span><span>${fmt(study.terms.t_hz / 1000)} kHz</span></div>
 <div class="x-buses">${["A", "B"]
   .map((key, i) => {
     const entry = view.buses[i];
     const count = view.plan.slice(i * 3, i * 3 + 3);
     const required = view.checks.find((r: Row) => r.id === "local/" + key);
     const busy = view.checks.find((r: Row) => r.id === "window/" + key);
     const devices = entry?.parts || [];
     return `<button type="button" data-location="${key}" class="x-bus" aria-pressed="${key === focus}">
        <span class="x-row"><b>总线 ${key}</b><span>${required.value} 路</span></span>
        <span class="x-chips">${count.map((n: number, j: number) => `<span>${["8", "16", "24"][j]} 位<b>× ${n}</b></span>`).join("")}</span>
        <span class="x-wire">${devices.length ? devices.map(([address, n]: number[]) => `<span title="${s(study.terms.parts[n - 1])}">${address}<small>${n * 8} 位</small></span>`).join("") : entry ? "未配置器件" : "无法分配完整读序列"}</span>
        <span class="x-row ${busy.status !== "pass" ? "x-loss" : ""}"><span>时钟</span><b>${busy.value} / ${busy.maximum}</b></span>
    </button>`;
   })
   .join("")}</div>`;
}
function detail(data: Row, exercise: Row, family: string, view: Row, focus: string) {
  const study = data.scopes[family],
    i = ["A", "B", "C"].indexOf(focus);
  if (family === "directbanks") {
    const entry = view.buses[i];
    return `<h3>总线 ${focus} · 读序列</h3><p class="caption">可用地址 · ${study.terms.selectors[i].join("、")}</p>
    ${entry?.parts?.length ? `<div class="x-part-list">${entry.parts.map(([addr, n, bytes]: [number, number, number[]]) => `<div><b>${s(study.terms.parts[n - 1])}</b><span>地址 ${addr}</span><span>${bytes.length} 字节</span></div>`).join("")}</div>` : `<p>${entry ? "没有已分配的器件" : "地址或读时钟不满足要求"}</p>`}`;
  }
  const unit = view.racks[i];
  return `<h3>${unit.name} 柜 · 两期总质量</h3>
 <div class="x-part-list"><div><span>柜体与固定设备</span><b>${measure(unit.tare, "g")}</b></div><div><span>首期 ${unit.first} 台</span><b>${measure(unit.after_first, "g")}</b></div><div><span>扩容后 ${unit.first + unit.added} 台</span><b>${measure(unit.after_second, "g")}</b></div><div><span>总质量余量</span><b class="${unit.weight_left < 0 ? "x-loss" : ""}">${measure(unit.weight_left, "g")}</b></div></div>`;
}
const glossary: Record<string, string> = {
  device: "设备",
  rack: "机架",
  print: "键盘",
  gallery: "键盘",
};
let kind = "facility",
  phase = "all",
  mode = "ready",
  query = "",
  selected = "",
  role = "reference",
  locationKey = "A";
const sourceRecord = (data: Row, row: Row) => {
  const book = data.libraries[row.library];
  const path = row.path.split("/").map(encodeURIComponent).join("/");
  const suffix = row.lines ? "#L" + row.lines[0] + "-L" + row.lines[1] : "";
  const address =
    "https://github.com/" + book.repository + "/blob/" + book.revision + "/" + path + suffix;
  return `<p class="x-source-term">${sourceLink(address, row.path)}${row.lines ? " · 第 " + row.lines[0] + " 行" : ""}</p>
 <p class="x-hash"><b>原始输入</b><code>${s(row.raw)}</code></p><p class="x-hash"><b>下载版本</b><code>${s(book.revision)}</code></p>`;
};
function provenance(data: Row, subject: Row, ex?: Row) {
  const extra = subject.unit === "device" ? "rack" : subject.unit === "rack" ? "device" : "";
  const anchor = extra && data.subjects[data.models[extra]];
  return `<details class="x-provenance"><summary>资料与评估器版本</summary>${sourceRecord(data, subject)}
    ${ex && anchor ? `<h3>配对${glossary[extra]} · ${s(anchor.label)}</h3>${sourceRecord(data, anchor)}` : ""}
    ${ex ? `<p class="x-hash"><b>合同</b><code>${s(ex.contract)}</code></p><p class="x-hash"><b>求解证书</b><code>${s(ex.certificate.digest)}</code></p>` : ""}
    <p class="x-hash"><b>评估器</b><code>${s(data.engine)}</code></p></details>`;
}
function exportRecord(data: Row, row: Row, key: string) {
  const ex = data.exercises[row.id];
  const item: Row = {
    format: "texsys.review.projection/1",
    producer: catalogueReceipt.digest,
    source: row,
    method: data.policy,
    engine: data.engine,
    library: data.libraries[row.library],
  };
  if (ex) {
    const meta = data.scopes[row.family],
      choice = ex.views[key];
    const terms = meta.terms;
    const study = { terms, form: meta.form, parameters: ex.parameters };
    const recipe = { family: row.family, field: ex.field, observed: ex.observation, study };
    const profile = {
      recipe,
      format: meta.format,
      runtime: meta.runtime,
      budget: meta.budget,
      variant: meta.variant,
      digest: ex.contract,
      source: ex.source,
    };
    Object.assign(item, {
      key,
      profile,
      certificate: ex.certificate,
      origin: ex.origin,
      choice,
      projection: data.media[choice.view],
    });
  }
  download(
    JSON.stringify(item, null, 2) + "\n",
    row.id + "-" + (ex ? key : "source") + ".json",
    "application/json",
  );
}
function panel(container: HTMLElement, data: Row, row: Row) {
  const ex = data.exercises[row.id];
  const header = `<div class="x-head"><div><p class="eyebrow">${glossary[row.unit]} · ${phases[row.phase]}</p><h2 id="x-title">${s(row.label)}</h2></div>
   <button class="button" id="x-export">${icon("export", 16)} ${ex ? "导出裁决" : "导出出处"}</button></div>`;
  if (!ex) {
    container.innerHTML =
      header +
      `<div class="x-absent">${outcome("indeterminate")}<h3>${s(reasons[row.issue] || row.issue)}</h3>
       <p>${row.decoded ? "原件已读取" : "原件读取未完成"} · ${row.projected ? "已提取工程参数" : "关键参数未确认"}</p></div>` +
      provenance(data, row);
    get("#x-export", container).onclick = () => exportRecord(data, row, "");
    return;
  }
  const study = data.scopes[row.family],
    isRack = row.family === "racksteps";
  if (!Object.hasOwn(ex.views, role)) role = "reference";
  if (!isRack && locationKey === "C") locationKey = "A";
  const attacks = Object.fromEntries(
    Object.keys(ex.views)
      .filter((k) => !Object.hasOwn(states, k))
      .map((k) => [k, "反例 · " + (negatives[k] || k)]),
  );
  const choice = ex.views[role],
    view = data.media[choice.view];
  const failures = view.checks.filter((v: Row) => v.status !== "pass");
  const model = ex.certificate.proof;
  const desc = failures.map((r: Row) => s(section(r))).join("、");
  container.innerHTML =
    header +
    `<div class="x-toolbar"><label>方案<select id="x-choice">${options({ ...states, ...attacks }, role)}</select></label>
   <div class="x-row x-verdict" aria-live="polite">${outcome(view.status)}<span>${failures.length ? desc + " 不满足" : "成本指数 " + fmt(view.quality.value) + " · " + (view.rewards.at_bound ? "最优" : "效率 " + pct(model.minimum, view.quality.value))}</span></div>
   </div>
   <div class="x-projection">
    <section class="x-picture"><div class="x-mini"><h3>${isRack ? "原位扩容" : "直连输入"}</h3><span class="caption">本类 ${data.representatives[row.form].length} 份声明</span></div>
    ${isRack ? racks(view, ex, locationKey) : bus(view, ex, study, locationKey)}
    <div class="x-subdetail">${detail(data, ex, row.family, view, locationKey)}</div></section>
    <section class="x-judgment"><div class="x-mini"><h3>硬约束</h3><span class="caption">${view.checks.length - failures.length} / ${view.checks.length} 满足</span></div>
       ${ruleTable(view.checks)}
       <div class="x-row x-notes"><span>最低成本指数 ${fmt(model.minimum)}</span><span>可行方案 ${fmt(model.feasible)}</span></div>
    </section>
   </div>
   <p class="x-hash"><b>本次裁决</b><code id="x-decision">${s(choice.decision)}</code></p>${provenance(data, row, ex)}`;
  get("#x-export", container).onclick = () => exportRecord(data, row, role);
  get<HTMLSelectElement>("#x-choice", container).onchange = (e) => {
    role = (e.target as HTMLSelectElement).value;
    const expanded = get<HTMLDetailsElement>(".x-provenance", container).open;
    panel(container, data, row);
    get<HTMLDetailsElement>(".x-provenance", container).open = expanded;
    get("#x-choice", container).focus({ preventScroll: true });
  };
  all("[data-location]", container).forEach(
    (button) =>
      (button.onclick = () => {
        locationKey = button.dataset.location!;
        all("[data-location]", container).forEach((el) =>
          el.setAttribute("aria-pressed", String(el === button)),
        );
        get(".x-subdetail", container).innerHTML = detail(data, ex, row.family, view, locationKey);
      }),
  );
}
function choose(root: HTMLElement, data: Row) {
  const base: Row[] = Object.values(data.subjects);
  const options = base.filter(
    (r) =>
      (kind === "all" ||
        kind === r.unit ||
        (kind === "keyboard" && glossary[r.unit] === "键盘") ||
        (kind === "facility" && ["device", "rack"].includes(r.unit))) &&
      (phase === "all" || r.phase === phase) &&
      (!query ||
        [r.label, r.id, r.path, r.issue, reasons[r.issue]]
          .join(" ")
          .toLowerCase()
          .includes(query.trim().toLowerCase())),
  );
  const byForm = new Set();
  const rows = options.filter((r) => {
    if (mode === "all") return true;
    if (mode === "blocked") return r.status === "indeterminate";
    if (r.status !== "pass") return false;
    if (mode === "miss")
      return data.media[data.exercises[r.id].views.uniform.view].status === "fail";
    if (mode === "new" && data.first_seen[r.form] !== r.phase) return false;
    if (mode === "one" || mode === "new") {
      if (byForm.has(r.form)) return false;
      byForm.add(r.form);
    }
    return true;
  });
  const out = get("#x-view", root),
    counter = get("#x-case-count", root),
    jump = get<HTMLInputElement>("#x-jump", root),
    picker = get<HTMLSelectElement>("#x-item", root);
  const back = get<HTMLButtonElement>("#x-prev", root),
    next = get<HTMLButtonElement>("#x-next", root);
  if (!rows.length) {
    counter.textContent = "无匹配项";
    picker.innerHTML = "<option>无匹配项</option>";
    picker.disabled = jump.disabled = back.disabled = next.disabled = true;
    jump.value = "";
    out.innerHTML =
      '<div class="x-absent"><h2>未找到匹配的声明</h2><p>更换型号或调整筛选条件。</p><button class="button" id="x-clear">清除筛选</button></div>';
    get("#x-clear", root).onclick = () => {
      query = "";
      kind = phase = "all";
      mode = "ready";
      setup(root, data);
      get("#x-search", root).focus();
    };
    return;
  }
  picker.disabled = jump.disabled = false;
  const position = Math.max(
    rows.findIndex((r) => r.id === selected),
    0,
  );
  const current = rows[position];
  selected = current.id;
  const begin = Math.min(Math.max(0, position - 49), Math.max(0, rows.length - 100));
  picker.innerHTML = rows
    .slice(begin, begin + 100)
    .map(
      (r, i) =>
        `<option value="${r.id}" ${r === current ? "selected" : ""}>${fmt(begin + i + 1)} · ${s(r.label)} · ${phases[r.phase]}</option>`,
    )
    .join("");
  counter.textContent = "/ " + fmt(rows.length);
  jump.max = String(rows.length);
  jump.value = String(position + 1);
  jump.setAttribute("aria-valuetext", `第 ${position + 1} 条，共 ${rows.length} 条`);
  back.disabled = position === 0;
  next.disabled = position === rows.length - 1;
  function select(id: string) {
    selected = id;
    choose(root, data);
  }
  picker.onchange = () => select(picker.value);
  jump.onchange = () => {
    if (jump.validity.valid && jump.value) select(rows[jump.valueAsNumber - 1].id);
    else jump.value = String(position + 1);
  };
  jump.onkeydown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      jump.blur();
      jump.focus({ preventScroll: true });
    }
    if (e.key === "Escape") jump.value = String(position + 1);
  };
  back.onclick = () => select(rows[position - 1].id);
  next.onclick = () => select(rows[position + 1].id);
  panel(out, data, current);
}
function setup(root: HTMLElement, data: Row) {
  root.innerHTML = `<div class="x-row x-title"><div><h1>设计与反例</h1><p>${fmt(data.counts.raw)} 份原始声明 · ${fmt(data.counts.executable)} 道任务 · ${data.counts.classes} 个决策类</p></div></div>
 <div class="panel x-choose"><div class="x-filters">
 <label>产品<select id="x-kind">${options(kinds, kind)}</select></label>
 <label>组别<select id="x-phase">${options(phases, phase)}</select></label>
 <label>状态<select id="x-mode">${options(scope, mode)}</select></label>
 <label>搜索型号或原因<input id="x-search" type="search" value="${s(query)}"></label></div>
 <div class="x-pick"><label>声明<select id="x-item"></select></label><div class="x-jump"><input id="x-jump" type="number" inputmode="numeric" aria-label="跳至第几条声明" aria-describedby="x-case-count" min="1" step="1" required><span aria-live="polite" id="x-case-count"></span></div>
 <div class="x-move"><button id="x-prev" class="button" aria-label="上一条声明" title="上一条声明">${icon("left", 18)}</button>
 <button id="x-next" class="button" aria-label="下一条声明" title="下一条声明">${icon("right", 18)}</button></div></div></div>
 <section class="panel x-sheet" id="x-view"></section>`;
  function change(id: string, update: (s: string) => void) {
    const el = get<HTMLSelectElement>("#x-" + id, root);
    el.onchange = () => {
      update(el.value);
      choose(root, data);
    };
  }
  change("kind", (value) => (kind = value));
  change("phase", (value) => (phase = value));
  change("mode", (value) => (mode = value));
  get<HTMLInputElement>("#x-search", root).oninput = (e) => {
    query = (e.target as HTMLInputElement).value;
    choose(root, data);
  };
  choose(root, data);
}
export async function cases(root: HTMLElement, args: string[]) {
  root.innerHTML = '<div class="panel x-sheet" role="status">正在校验评估记录…</div>';
  if (args.length) {
    if (!Object.hasOwn(kinds, args[0]) || !Object.hasOwn(phases, args[1]))
      throw Error("未知产品组");
    kind = args[0];
    phase = args[1];
    mode = "ready";
    query = "";
    selected = "";
    role = Object.hasOwn(states, args[2]) ? args[2] : "reference";
  }
  const data = await (cache ??= load());
  if (root.isConnected) setup(root, data);
}
