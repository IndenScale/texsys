/** Inspect each accepted or withheld input against the receipt of the same experimental arm. */
import { gunzipSync } from "fflate";
import {
  s,
  type Row,
  fmt,
  read,
  unwrap,
  unpack,
  all,
  get,
  options,
  toggles,
  attach,
  icon,
  sourceLink,
  evidence,
  download,
} from "./base";
import { comparePlans } from "./lineage_views";

const cohorts: Record<string, string> = {
  keyboard: "键盘检具",
  planes: "双平面配线",
  publication: "设施功率",
  dispatch: "网络资料分派",
};
const copies: Record<string, string> = {
  keyboard: "配置",
  planes: "设备定义",
  publication: "地址",
  dispatch: "资料组",
};
const stages: Record<string, string> = {
  blind: "两批留出",
  first: "首次留出",
  second: "独立复验",
  dev: "开发",
  all: "全部",
};
const modes: Record<string, string> = {
  all: "所有记录",
  added: "首次有题",
  ready: "本轮有题",
  blocked: "本轮无题",
  prior: "仅旧入口有题",
};
const kinds: Record<string, string> = {
  qmk: "固件定义",
  wireless: "新分支配置",
  module: "模块",
  declaration: "设备模板",
  ports: "端口配置",
  publication: "公开资料",
};
const tracks: Record<string, string> = {
  declared: "检测排程",
  planes: "网络端口",
  cabinet: "失柜预留",
  central: "冷源备用",
  dualfeed: "双路供电",
  joint: "供电与冷源",
};
const issues: Record<string, string> = {
  insufficient_resilient_capacity: "故障后容量不足",
  no_service_ports: "无合用的业务端口",
  no_template_interfaces: "缺接口表",
  no_quality_alternative: "缺可区分的备选方案",
  role_unclear: "端口角色不明确",
  administrative_override: "状态受外部配置影响",
  alias_collision: "别名冲突",
  column_names: "列名不完整",
  file_count: "文件数量不符",
  missing_platform: "缺平台标识",
  missing_port_map: "缺端口映射",
  missing_rate: "缺端口速率",
  mode_notation: "模式标注无法解析",
  not_interface_table: "未确认接口表",
  numeric_field: "数值不明确",
  partial_parent: "同组端口不完整",
  platform_conflict: "平台冲突",
  repeated_key: "字段重复",
  restricted_interface: "接口受限",
  reused_lane: "通道重复使用",
  short_or_unlabelled_row: "条目不完整",
  static_dynamic_conflict: "静态与动态定义冲突",
  unconfirmed_mode: "工作模式未确认",
  unknown_default: "默认配置未确认",
  unknown_parent_lanes: "所属通道不明",
  unsupported_group_space: "端口组超出模型范围",
  duplicate_interface: "接口重复",
  ambiguous_pins: "引脚定义冲突",
  layout_count: "布局数量超出范围",
  layout_size: "键位数超出范围",
  no_efficiency_range: "缺可区分的备选方案",
  no_indexed_setting: "检具没有可行设置",
  overlapping_keys: "声明键位重叠",
  rotated_key: "含旋转键位",
  unassigned_direct: "直接连接引脚缺项",
  no_supported_clause: "没有受支持的完整功率声明",
  not_resolved: "功率声明未能确认",
  transport: "传输失败",
  http_404: "资料未找到",
  http_403: "访问受限",
  http_504: "网关超时",
  http_301: "地址永久重定向",
  http_302: "地址临时重定向",
  rack_unbounded: "柜上限不明确",
  it_unbounded: "IT 条件不明确",
  upstream: "上游电源",
  other_power: "其他功率角色",
  other_unit: "其他单位",
  unclosed_statement: "语句未闭合",
  preceding_qualifier: "前文限定",
  following_qualifier: "后文限定",
  neighboring_context: "相邻条件",
};
const reason = (why: string) => issues[why] || why;
let catalog: Row | undefined,
  files: Record<string, string> | undefined,
  part = "",
  packet: Row = {};
const decode = (v: string) => read(gunzipSync(unpack(v)));
function records(): Row {
  if (!catalog) catalog = decode(unwrap("inventory"));
  return catalog!;
}
function loadProposal(id: string) {
  files ??= JSON.parse(unwrap("proposals")) as Record<string, string>;
  const label = records().index[id];
  if (part !== label) {
    packet = decode(files[label]);
    part = label;
  }
  return packet[id];
}
function channel(r: Row) {
  return r.version === 45
    ? "publication"
    : r.version === 43
      ? "planes"
      : r.kind === "qmk" || r.kind === "wireless"
        ? "keyboard"
        : "dispatch";
}
function title(r: Row) {
  const raw = r.label.replace(/^keyboards\//, "").replace(/\/(keyboard|info)\.json$/, "");
  const parts = raw.split(" / ");
  return parts.length === 2 && parts[1].toLowerCase().startsWith(parts[0].toLowerCase() + " ")
    ? parts[1]
    : raw;
}
const carries = (r: Row) => r.links.length > 0;
function pick(r: Row, mode: string) {
  return mode === "added"
    ? carries(r) && !r.prior
    : mode === "ready"
      ? carries(r)
      : mode === "prior"
        ? r.prior && !carries(r)
        : mode === "blocked"
          ? !carries(r)
          : true;
}
function rows(kind: string, stage: string) {
  return Object.values<Row>(records().groups).filter(
    (r) =>
      channel(r) === kind &&
      (stage === "all" || (stage === "blind" ? r.phase !== "dev" : stage === r.phase)),
  );
}
function press(root: HTMLElement, tag: string, v: string) {
  for (const b of all("[data-" + tag + "]", root))
    b.setAttribute("aria-pressed", String(b.getAttribute("data-" + tag) === v));
}
function summary(a: Row[]) {
  const issued = a.filter(carries);
  return {
    total: a.length,
    observed: a.filter((r) => r.observed).length,
    ready: issued.length,
    earlier: a.filter((r) => r.prior).length,
    added: issued.filter((r) => !r.prior).length,
    kept: a.filter((r) => r.prior || carries(r)).length,
    unissued: a.length - issued.length,
    classes: new Set(issued.flatMap((r) => r.links.map((l: Row) => l.scope + "/" + l.form))).size,
  };
}
const number = (a: number, b: number) => `${fmt(a)} <small>/ ${fmt(b)}</small>`;
function card(k: string, phase: string) {
  const m = summary(rows(k, phase)),
    caption =
      k === "publication"
        ? "有题的资料地址"
        : k === "keyboard"
          ? "有题的键盘配置"
          : "有题的接口定义";
  const path = `#study/lineage/${k}/${phase}/`;
  return `<article class="l-summary" data-card="${k}"><div><h3>${cohorts[k]}</h3><span>第 ${k === "keyboard" ? 44 : k === "planes" ? 43 : 45} 轮</span></div>
 <strong class="l-big">${number(m.ready, m.total)}</strong><span>${caption}</span>
 <div class="l-band" aria-hidden="true"><i style="width:${m.total ? (100 * (m.ready - m.added)) / m.total : 0}%"></i><i style="width:${m.total ? (100 * m.added) / m.total : 0}%"></i></div>
 <div><span>读出条件 <b>${fmt(m.observed)}</b></span><span>决策类 <b>${fmt(m.classes)}</b></span></div>
 <div class="l-ties"><a href="${path}${m.added ? "added" : "all"}">${m.added ? "首次有题 " + fmt(m.added) : "查看全部"} ${icon("open", 14)}</a><a href="${path}blocked">未出题 ${fmt(m.unissued)} ${icon("open", 14)}</a></div></article>`;
}
let period = "blind";
export function tracePanel(root: HTMLElement) {
  root.innerHTML = `<div class="x-head"><div><p class="eyebrow">跨产品迁移</p><h2>多少份资料能生成设计任务？</h2></div>
 ${toggles("discovery", stages, period, "迁移批次")}</div>
 <div class="l-dashboard" aria-live="polite"></div>
 <div class="x-row l-notes"><span>每份输入至多计一次。首次有题按各轮旧入口对照。</span><a class="link" href="#study/lineage">逐件核对 ${icon("open", 15)}</a></div>`;
  const refresh = () => {
    get(".l-dashboard", root).innerHTML = ["keyboard", "planes", "publication"]
      .map((k) => card(k, period))
      .join("");
  };
  attach(root, "discovery", (p) => {
    period = p;
    press(root, "discovery", p);
    refresh();
  });
  refresh();
}
function labelControl(
  id: string,
  label: string,
  entries: Record<string, string>,
  selected: string,
) {
  return `<label>${s(label)}<select id="l-${id}">${options(entries, selected)}</select></label>`;
}
function facts(row: Row) {
  const m = row.metadata,
    d = m.layout;
  const addresses: Record<string, string> = {
    banks: "行列矩阵",
    direct: "直接连接",
    unspecified: "接线未定",
  };
  const state: Record<string, string> = {
    unspecified: "阶段未注明",
    available: "可用",
    current: "当前",
    planned: "规划",
    installed: "已安装",
    initial: "初期",
    future: "未来",
  };
  const data: string[] = [];
  if (d?.size)
    data.push(
      `${d.size.join(" × ")} 地址`,
      addresses[d.wiring] || "引脚未确认",
      d.variants + " 个布局",
      ...(d.split ? ["分体"] : []),
    );
  if (m.facts?.length)
    for (const fact of m.facts)
      data.push(
        `第 ${fact.pages.join("、")} 页 · ${fact.role === "rack" ? "每柜上限" : "IT 功率"} ${fmt(fact.watts / 1000, 3)} kW · ${state[fact.phase] || fact.phase}`,
      );
  if (m.view)
    data.push(
      (
        {
          template: "逻辑端口",
          static: "固定端口表",
          both: "两类端口定义",
          breakout: "端口拆分",
        } as Record<string, string>
      )[m.view] || m.view,
    );
  if (m.shared) data.push("含共同失效的端口组");
  return data.length ? `<p class="l-facts">${data.map(s).join(" · ")}</p>` : "";
}
function provenance(row: Row) {
  const m = row.metadata;
  const history = m.previous_tasks?.length
    ? `<dt>原有任务</dt><dd>${m.previous_tasks.map(s).join(" · ")}</dd>`
    : "";
  const names = row.files.map((f: Row) => `<dt>${s(f.name)}</dt><dd>${s(f.stamp)}</dd>`).join("");
  return `<details class="l-provenance"><summary>来源与核验记录${row.files.length ? " · " + row.files.length + " 份文件" : ""}</summary>
 <dl><dt>分组</dt><dd>${s(row.uid)} · ${stages[row.phase]}</dd>${names}${history}
 ${m.facts?.map((f: Row) => `<dt>功率取值依据</dt><dd>${s(f.trace)}</dd>`).join("") || ""}
 ${row.links.map((b: Row) => `<dt>${tracks[b.scope]} · ${s(b.task)}</dt><dd>${s(b.contract)}</dd>`).join("")}
 <dt>${s(row.receipt)}</dt><dd>${s(evidence.inputs[row.receipt])}</dd></dl></details>`;
}

const variantName = (row: Row) => {
  if (!["qmk", "wireless"].includes(row.kind) || !row.files.length) return "";
  return row.files
    .at(-1)
    .name.replace(/^keyboards\//, "")
    .replace(/\/(keyboard|info)\.json$/, "");
};
function details(node: HTMLElement, r: Row) {
  const raw = { identity: records().identity, group: r, receipt: evidence.inputs[r.receipt] };
  const ready = carries(r);
  const subtitle = ready
    ? r.prior
      ? "两条入口都有题"
      : "首次有题"
    : r.prior
      ? "仅原入口有题"
      : "未决";
  const hints = r.metadata.evidence?.map(reason).map(s).join("、");
  let scope = r.links[0]?.scope;
  const action = `<button class="button" id="l-export">${icon("export", 16)} 导出${ready ? "方案与裁决" : "未决记录"}</button>`;
  node.innerHTML = `<div class="l-labels"><span>第 ${r.version} 轮 ${stages[r.phase]} · ${kinds[r.kind]}<b class="${ready ? "a-good" : ""}">${subtitle}</b></span>${action}</div>
 <div class="l-heading"><h2 data-origin="${s(r.uid)}">${s(title(r))}</h2>${r.metadata.url ? sourceLink(r.metadata.url, "资料地址") : ""}</div>
 ${variantName(r) ? `<p class="l-path">${s(variantName(r))}</p>` : ""}
 ${facts(r)}
 <div class="l-progress">${[
   [r.files.length ? "已取得原件" : "未取得原件", !!r.files.length],
   [r.observed ? "读出条件" : "条件未齐", r.observed],
   [ready ? r.links.length + " 道任务" : "未签发", ready],
 ]
   .map(([label, ok]) => `<span class="${ok ? "l-lit" : ""}">${s(label)}</span>`)
   .join("")}</div>
 ${hints ? `<details class="l-hints"><summary>其他功率线索</summary><p>${hints}</p></details>` : ""}
 ${r.links.length > 1 ? toggles("question", Object.fromEntries(r.links.map((b: Row) => [b.scope, tracks[b.scope]])), scope, "专业任务") : ""}
 <section class="l-stage"></section>${provenance(r)}`;
  const save = (body: Row, label: string) =>
    download(
      JSON.stringify({ ...raw, ...body }, null, 2) + "\n",
      `texsys-${r.uid}-${label}.json`,
      "application/json",
    );
  const stage = get(".l-stage", node),
    button = get("#l-export", node);
  if (!ready) {
    stage.innerHTML = `<div class="l-block"><p class="eyebrow">本轮停止原因</p><h3>${s(reason(r.reason))}</h3>${r.prior ? "<p>此前的任务保留原来的适用范围。</p>" : ""}</div>`;
    button.onclick = () => save({ format: "texsys.lineage.source/1" }, "source");
    return;
  }
  function show() {
    const entry = r.links.find((b: Row) => b.scope === scope),
      obj = loadProposal(entry.id);
    comparePlans(stage, obj, (role: string) => {
      button.onclick = () =>
        save(
          {
            format: "texsys.lineage.submission/1",
            item: obj.item,
            role,
            result: obj.options[role],
          },
          scope + "-" + role,
        );
    });
  }
  attach(node, "question", (key) => {
    scope = key;
    press(node, "question", key);
    show();
  });
  show();
}
const variant = (v: string, opts: Record<string, string>, fallback: string) =>
  Object.hasOwn(opts, v) ? v : fallback;
export function traceBrowser(root: HTMLElement, args: string[]) {
  let lane = variant(args[0], cohorts, "keyboard"),
    phase = variant(args[1], stages, "blind"),
    scope = variant(args[2], modes, "added");
  let term = "",
    block = "",
    cursor = 0;
  root.innerHTML = `<div class="x-row x-title"><div><h1>从原件到裁决</h1><p>查看工程条件、停止原因和原始判据</p></div>${toggles("family", cohorts, lane, "工程资料")}</div>
 <section class="panel l-tools">
 ${labelControl("stage", "实验分组", stages, phase)}
 ${labelControl("state", "签发状态", modes, scope)}
 <label>查找原件<input type="search" id="l-query" placeholder="型号、文件名或来源"></label>
 <button type="button" class="button" id="l-reset">${icon("restart", 16)} 重置</button></section>
 <div id="l-totals" aria-label="本组统计，不受查找和签发筛选影响"></div>
 <div class="l-wrap"><aside class="panel l-index"><div id="l-reasons"></div>
 <div class="l-labels"><strong id="l-tally" aria-live="polite"></strong><div class="l-pager"><button id="l-prev" class="square" aria-label="上一份原件">${icon("left")}</button><button id="l-next" class="square" aria-label="下一份原件">${icon("right")}</button></div></div>
 <div id="l-list" aria-label="匹配的原件"></div></aside>
 <article class="panel l-detail" aria-label="原件与方案"></article></div>`;
  const state = get<HTMLSelectElement>("#l-state", root),
    batch = get<HTMLSelectElement>("#l-stage", root),
    query = get<HTMLInputElement>("#l-query", root);
  const list = get("#l-list", root),
    detail = get(".l-detail", root);
  const prior = get<HTMLButtonElement>("#l-prev", root),
    next = get<HTMLButtonElement>("#l-next", root);
  let pool: Row[] = [],
    result: Row[] = [];
  function position(move: number) {
    cursor = Math.max(0, Math.min(move, result.length - 1));
    prior.disabled = cursor === 0;
    next.disabled = cursor >= result.length - 1;
    get("#l-tally", root).textContent = result.length
      ? `${fmt(cursor + 1)} / ${fmt(result.length)}`
      : "没有匹配的原件";
    if (!result.length) {
      list.replaceChildren();
      detail.innerHTML = `<div class="l-none"><h2>没有符合当前条件的记录</h2><button class="button">显示本组全部</button></div>`;
      get("button", detail).onclick = () => {
        clear();
        refresh();
      };
      return;
    }
    const start = Math.min(Math.max(0, cursor - 3), Math.max(0, result.length - 8));
    list.innerHTML = result
      .slice(start, start + 8)
      .map(
        (
          r,
          i,
        ) => `<button data-input-row="${start + i}" aria-pressed="${start + i === cursor}"><span>${s(title(r))}</span>
 ${variantName(r) ? `<code>${s(variantName(r))}</code>` : ""} <small>${kinds[r.kind]} · ${carries(r) ? (r.prior ? "有题" : "首次有题") : s(reason(r.reason))}</small></button>`,
      )
      .join("");
    if (matchMedia("(max-width: 820px)").matches) {
      const chosen = get("[data-input-row][aria-pressed=true]", list);
      list.scrollLeft +=
        chosen.getBoundingClientRect().left - list.getBoundingClientRect().left - 2;
    }
    attach(list, "input-row", (v, btn) => {
      const byKey = btn.matches(":focus-visible");
      position(Number(v));
      if (byKey) get("[data-input-row][aria-pressed=true]", list).focus({ preventScroll: true });
      if (matchMedia("(max-width: 820px)").matches) detail.scrollIntoView({ block: "start" });
    });
    details(detail, result[cursor]);
  }
  prior.onclick = () => position(cursor - 1);
  next.onclick = () => position(cursor + 1);
  function filter() {
    result = pool.filter(
      (r) =>
        pick(r, scope) &&
        (!block || r.reason === block) &&
        (!term ||
          [r.label, r.uid, r.metadata.domain, r.metadata.url, ...r.files.map((f: Row) => f.name)]
            .join(" ")
            .toLowerCase()
            .includes(term)),
    );
    position(0);
  }
  function clear() {
    term = query.value = "";
    block = "";
    scope = state.value = "all";
  }
  function refresh() {
    pool = rows(lane, phase).sort(
      (a, b) =>
        Number(pick(b, "added")) - Number(pick(a, "added")) ||
        Number(carries(b)) - Number(carries(a)) ||
        a.label.localeCompare(b.label, "zh-CN") ||
        a.uid.localeCompare(b.uid),
    );
    batch.value = phase;
    state.value = scope;
    press(root, "family", lane);
    const stats = summary(pool);
    const blocked: Record<string, number> = {};
    for (const r of pool) if (r.reason) blocked[r.reason] = (blocked[r.reason] || 0) + 1;
    const opts = Object.fromEntries(
      Object.entries(blocked)
        .sort((a, b) => b[1] - a[1])
        .map(([key, n]) => [key, reason(key) + " · " + fmt(n)]),
    );
    get("#l-reasons", root).innerHTML = labelControl(
      "why",
      "按本组停止原因筛选",
      { "": "不限原因", ...opts },
      block,
    );
    get<HTMLSelectElement>("#l-why", root).onchange = (ev) => {
      block = (ev.target as HTMLSelectElement).value;
      if (block) scope = state.value = "blocked";
      filter();
    };
    const labels = [
      ["原始" + copies[lane], stats.total],
      ["旧入口有题", stats.earlier],
      ["本轮有题", stats.ready],
      ["首次有题", stats.added],
      ["两者并集", stats.kept],
      ["本轮决策类", stats.classes],
    ];
    get("#l-totals", root).innerHTML =
      `<div class="l-numbers">${labels.map(([title, n]) => `<div><span>${title}</span><b>${fmt(Number(n))}</b></div>`).join("")}</div>`;
    filter();
  }
  attach(root, "family", (v) => {
    lane = v;
    clear();
    refresh();
  });
  state.onchange = () => {
    scope = state.value;
    block = "";
    get<HTMLSelectElement>("#l-why", root).value = "";
    filter();
  };
  batch.onchange = () => {
    phase = batch.value;
    block = "";
    refresh();
  };
  query.oninput = () => {
    term = query.value.trim().toLowerCase();
    filter();
  };
  get("#l-reset", root).onclick = () => {
    phase = "all";
    clear();
    refresh();
  };
  refresh();
}
