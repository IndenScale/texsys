import { gunzipSync, strFromU8, unzipSync } from "fflate";
export type Row = Record<string, any>;
export const get = <T extends HTMLElement = HTMLElement>(q: string, root: ParentNode = document) =>
  root.querySelector<T>(q)!;
export const all = <T extends HTMLElement = HTMLElement>(q: string, root: ParentNode = document) =>
  Array.from(root.querySelectorAll<T>(q));
export function unwrap(name: string) {
  const el = document.getElementById(name)!;
  const value = el.textContent!.trim();
  el.remove();
  return value;
}
export const unpack = (s: string) => Uint8Array.from(atob(s), (x) => x.charCodeAt(0));
export const read = (b: Uint8Array) => JSON.parse(strFromU8(b));
export const { book, matrix, logs, exchange, evidence, catalogueReceipt, records } = read(
  gunzipSync(unpack(unwrap("index"))),
);
const archive: Record<string, string> = JSON.parse(unwrap("packets"));
const native = JSON.parse(unwrap("native"));
export const subjects: Record<string, Row> = book.subjects;
export const tasks: Record<string, Row> = book.tasks;
export const family: Record<string, string[]> = book.dictionary.families;
export const rules: Record<string, string> = book.dictionary.rules;
export const units: Record<string, string> = book.dictionary.units;
export const allKeys = Object.keys(subjects);
export const allTasks = Object.keys(tasks);
export const tally = (items: string[]) => new Set(items.map((k) => tasks[k].equivalent)).size;
export const s = (v: unknown) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!,
  );
export const fmt = (n: number, decimals = 2) =>
  typeof n === "number" && Number.isFinite(n)
    ? n.toLocaleString("zh-CN", { maximumFractionDigits: decimals })
    : "—";
export const pct = (n: number, total: number) =>
  total ? ((100 * n) / total).toFixed(1) + "%" : "—";
export const codeGroup = (code: string) => (code.startsWith("V") ? code.slice(0, 3) : code[0]);
export const domain = (kind: string) =>
  ["qmk", "via", "zmk", "board"].includes(kind) ? "keyboard" : "aidc";
export const language: Record<string, string> = {
  qmk: "QMK",
  via: "VIA",
  zmk: "ZMK",
  html: "技术页",
  pdf: "设计文档",
  board: "KiCad",
  structured: "训练配置",
};
export const descriptions: Record<string, string> = {
  K: "键盘首批",
  A: "计算系统首批",
  R: "设施设计首批",
  Y: "固件扩展一",
  Z: "固件扩展二",
  W: "固件扩展三",
  X: "计算站点复验",
  P: "其他设施设计",
  U: "异构计算站点",
  B: "设备清单",
  C: "设施公开资料",
  H: "厂商设计文档",
  D: "计算资源表",
  J: "系统配置表",
  M: "电路板开发组",
  N: "电路板留出组",
  V51: "训练 5.1",
  V60: "训练 6.0",
  V61: "训练 6.1",
};
export const stages: Record<string, string> = {
  verified: "可出题",
  partial: "证据不全",
  conditional: "有待确认",
  error: "读取错误",
  quarantine: "冲突隔离",
  unsupported: "范围外",
  unavailable: "未取得",
};
export const outcomes: Record<string, string> = {
  fail: "未通过",
  pass: "通过",
  error: "执行错误",
  indeterminate: "无法判定",
  action_error: "程序无输出",
  no_action: "未提交",
};
export const statusName = (v: string) => outcomes[v] || stages[v] || v;
export const translations: Record<string, string> = {
  unresolved_table_partition: "表格中的分区与设备数量无法对齐",
  via_non_switch_legend: "布局包含非开关标注",
  via_kle_row: "布局行结构不符合提取条件",
  zmk_multiple_transforms: "存在多个矩阵映射，缺少选择依据",
  unresolved_rack_limit: "机柜容量上限不明确",
  conflict_it: "IT 负荷的证据相互冲突",
  no_multi_node_problem: "仅有单节点，不能派生多节点分配问题",
  need_physical_node_and_package_cardinality: "缺少同一范围的节点数和每节点设备数",
  generic_cpu_model: "记录未给出可唯一核对的处理器型号",
  "no trade-off between distinct test frames": "有效接点没有测试帧数的取舍",
  no_supported_switch_block: "未找到完整、可识别的开关组",
  unresolved_key_endpoints: "部分接点的两个端点未确定",
  retrieval_failed: "未取得原始文件",
  need_reconciled_rack_and_feed_schedule: "机柜功率、供电路径和额定值无法对齐",
  rack_nameplate_sum_differs_from_it: "机柜额定值之和与 IT 负荷不同",
  series_device_required: "未找到唯一串联器件",
  "matrix cardinality": "矩阵尺寸超出支持范围",
  conflict_site_accelerators: "设备总数与节点清单存在冲突",
  need_single_it_load: "无法确定单一设计负荷",
  shared_series_device: "多个接点共用串联器件",
  contact_outside_matrix: "有接点超出矩阵范围",
  apparent_power_separate: "视在功率不足以确定有功功率",
  multiple_operating_states: "多种运行状态缺少唯一适用工况",
  zmk_missing_explicit_transform: "资料缺显式行列映射",
  insufficient_study_bays: "给定设备位不足以承担热负荷",
  ambiguous_placement: "元件位号或安装面有多种解释",
  fractional_rack_rating: "单柜额定值超出整数功率模型",
  model_conflict: "运行日志与清单的设备型号不符",
  count_conflict: "清单与日志的数量或观察范围冲突",
  duplicate_field: "原件含重复字段",
  malformed_record: "硬件观测行不完整",
  native_load: "KiCad 原生引擎未能读取板文件",
  no_exchange_witness: "缺少交换格式的对照记录",
  alternative_footprint_or_parallel_contact: "同一端点对存在多种装配解释",
  direct_or_common_return: "共用回路不适用于该扫描假设",
  none: "未记录",
  no_log: "缺少配对日志",
  alias_pending: "型号别名待核",
  unknown: "硬件字段缺项",
  local_scope: "确认单节点探针范围",
  no_observation: "日志缺少硬件观测",
  exact: "同名字段相符",
};
export const labelIssue = (v: string) => translations[v] || translations[v.split(":")[0]] || v;
export const outcome = (v: string) =>
  `<span class="status ${s(v)}"><i></i>${s(statusName(v))}</span>`;
export const sourceLink = (url: string, title = "原始资料") => {
  try {
    const u = new URL(url);
    if (u.protocol === "https:" && !u.username && !u.password)
      return `<a class="source-link" aria-label="打开原始资料 ${s(title)}" href="${s(u.href)}" target="_blank" rel="noreferrer noopener">${s(title)} ${icon("external", 15)}</a>`;
  } catch {
    /* Non-URL locators remain plain text. */
  }
  return `<span>${s(title)}未取得</span>`;
};
export const digest = async (data: Uint8Array) =>
  "sha256:" +
  Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", data.slice().buffer)))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
const keep = new Map<string, Promise<Row>>();
async function packet(name: string) {
  const bytes = unpack(archive[name]);
  const meta = tasks[name];
  if ((await digest(bytes)) !== meta.archive) throw Error("压缩包校验失败");
  const files = unzipSync(bytes);
  const receipt = read(files["receipt.json"]);
  if (
    receipt.key !== name ||
    receipt.contract !== meta.contract ||
    (await digest(files["receipt.json"])) !== meta.receipt
  )
    throw Error("回执与任务不符");
  const data = read(files["record.json"]);
  if (
    data.key !== name ||
    data.contract.digest !== meta.contract ||
    data.assessments.best.candidate !== receipt.candidate
  )
    throw Error("读取方案的版本不符");
  await Promise.all(
    Object.entries<string>(receipt.files).map(async ([k, seal]) => {
      if (!files[k] || (await digest(files[k])) !== seal) throw Error("缺文件或指纹不符 · " + k);
    }),
  );
  return { data, files, bytes };
}
export function getTask(name: string) {
  if (!Object.hasOwn(tasks, name)) throw Error("没有此项任务");
  if (!keep.has(name)) {
    if (keep.size >= 5) keep.delete(keep.keys().next().value as string);
    keep.set(
      name,
      packet(name).catch((e) => {
        keep.delete(name);
        throw e;
      }),
    );
  }
  return keep.get(name)!;
}
export async function physical(asset: string) {
  const k = native[asset];
  const bytes = unpack(k.body);
  if ((await digest(bytes)) !== k.digest) throw Error("几何文件版本不符");
  return { bytes, files: unzipSync(bytes) };
}
export function download(
  bytes: Uint8Array | string,
  name: string,
  type = "application/octet-stream",
) {
  const blob = new Blob([typeof bytes === "string" ? bytes : bytes.slice().buffer], { type });
  const a = document.createElement("a");
  const url = URL.createObjectURL(blob);
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
export const alertUser = (msg: string) => {
  const note = get("#notice");
  note.textContent = msg;
  note.classList.add("on");
  const id = (note.dataset.note = String(performance.now()));
  setTimeout(() => {
    if (id === note.dataset.note) note.classList.remove("on");
  }, 4100);
};
const paths: Record<string, string> = {
  search: "M18 18 22 22M19 11a8 8 0 1 1-16 0 8 8 0 1 1 16 0",
  open: "M5 12h14m-6-6 6 6-6 6",
  left: "m15 5-7 7 7 7",
  right: "m9 5 7 7-7 7",
  down: "m5 9 7 7 7-7",
  external: "M14 4h6v6m0-6-10 10m0-9H5q-2 0-2 2v12q0 2 2 2h12q2 0 2-2v-5",
  export: "M12 3v12m-4-4 4 4 4-4M4 15v4q0 2 2 2h12q2 0 2-2v-4",
  moon: "M21 14a9 9 0 0 1-11-11A9.2 9.2 0 1 0 21 14Z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.6 1.6m10.8 10.8L19 19M19 5l-1.6 1.6m-10.8 10.8L5 19",
  stack: "M2 7 12 2l10 5-10 5L2 7Zm0 5 10 5 10-5M2 17l10 5 10-5",
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  cube: "M12 2 3 7v10l9 5 9-5V7L12 2ZM3 7l9 5 9-5M12 12v10",
  chart: "M3 4v16h18M7 16v-4m5 4V5m5 11V8",
  check: "m4 12 5 5L20 6",
  close: "m6 6 12 12M6 18 18 6",
  audit: "m4 6 2 2 4-4m3 3h8M4 13l2 2 4-4m3 3h8M4 20h6m3 0h8",
  file: "M14 2H5v20h14V7l-5-5Zm0 0v6h5M8 13h8m-8 4h6",
  filter: "M3 6h5m5 0h8M3 18h10m5 0h3M8 3h5v6H8zM13 15h5v6h-5z",
  restart: "M4 4v6h6m-6 0a8 8 0 1 1 .6 6",
  back: "M21 12H3m7-7-7 7 7 7",
  expand: "M3 9V3h6M15 3h6v6M3 15v6h6m6 0h6v-6",
  play: "M7 4v16l13-8L7 4Z",
  pause: "M7 4v16m10-16v16",
  print: "M6 8V3h12v5M6 18H2V8h20v10h-4M6 14h12v8H6zM17 11h2",
  chain:
    "M10 13a4.5 4.5 0 0 0 6 0l4-4a4.5 4.5 0 0 0-6-6l-2 2M14 11a4.5 4.5 0 0 0-6 0l-4 4a4.5 4.5 0 0 0 6 6l2-2",
};
export function icon(name: string, size = 18) {
  return `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name] ?? paths.file}"/></svg>`;
}
export const options = (choices: Record<string, string>, selected: string) =>
  Object.entries(choices)
    .map(
      ([v, label]) =>
        `<option value="${s(v)}" ${v === selected ? "selected" : ""}>${s(label)}</option>`,
    )
    .join("");
export const toggles = (
  id: string,
  choices: Record<string, string>,
  selected: string,
  label: string,
) =>
  `<div role="group" class="segments" aria-label="${s(label)}">${Object.entries(choices)
    .map(
      ([value, title]) =>
        `<button data-${id}="${s(value)}" aria-pressed="${value === selected}">${s(title)}</button>`,
    )
    .join("")}</div>`;
export function attach(
  root: ParentNode,
  name: string,
  fn: (value: string, node: HTMLElement) => void,
) {
  all("[data-" + name + "]", root).forEach((el) =>
    el.addEventListener("click", () => fn(el.getAttribute("data-" + name)!, el)),
  );
}
export function hero(label: string, title: string, copy: string, action = "") {
  return `<header class="hero"><div><p class="eyebrow">${s(label)}</p><h1>${s(title)}</h1><p>${s(copy)}</p></div>${action}</header>`;
}
export const jump = (path: string, label: string) =>
  `<a class="link" href="#${s(path)}">${s(label)} ${icon("open", 15)}</a>`;
export function outputError(node: HTMLElement, e: unknown) {
  node.innerHTML = `<section class="blank" role="alert"><h2>无法读取证据</h2><p>${s((e as Error).message)}</p><button class="button" id="retry">重新读取</button></section>`;
  get("#retry", node).onclick = () => location.reload();
}
