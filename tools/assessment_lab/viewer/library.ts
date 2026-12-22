import {
  type Row,
  get,
  all,
  attach,
  s,
  icon,
  subjects,
  getTask,
  outcome,
  descriptions,
  codeGroup,
  family,
  language,
  logs,
  book,
  rules,
  units,
  fmt,
  download,
  toggles,
  sourceLink,
  labelIssue,
  jump,
  outputError,
  alertUser,
} from "./base";
import { pathBack, related, kindName } from "./catalog";
import {
  drawDiagram,
  choices,
  selectState,
  mapState,
  mainKey,
  scenario,
  rowLabel,
  variants,
  slot,
} from "./plot";

const split = (m: Row) =>
  (({ dev: "开发", reserve: "预留", external: "外部" }) as Record<string, string>)[m.split];
const tags: Record<string, string> = {
  accelerators: "每节点设备数",
  it: "IT 负荷",
  nodes: "节点数",
  node_group: "节点组",
  feeds: "供电路径",
  rack_type: "机柜类型",
  rack_schedule_w: "机柜功率",
  rack_count: "机柜数量",
  ups: "不间断电源",
  total: "总数",
  liquid: "液冷",
  air: "风冷",
};
const field = (label: string, value: unknown) =>
  `<div class="pair"><dt>${s(label)}</dt><dd>${s(value)}</dd></div>`;
const seal = (name: string, value: string) =>
  value ? `<div class="seal"><span>${s(name)}</span><code>${s(value)}</code></div>` : "";

function basis(id: string, packet?: Row) {
  const m = subjects[id];
  const v = m.details;
  const r = logs.reviews[id];
  const x = v.fields;
  const cols = [
    field("输入形式", language[m.kind]),
    field("取样组", descriptions[codeGroup(id)] + " · " + split(m)),
  ];
  if (x)
    cols.push(
      field("提交者", x.owner),
      field("每节点 CPU", x.cpus + " × " + x.cpu_model),
      field("每节点设备", x.devices + " × " + x.device_model),
      field("声明数量", x.units + " 节点"),
    );
  if (v.comparison)
    cols.push(
      field("硬件观察", labelIssue(v.comparison)),
      field("作业规模对账", v.allocation_supported ? "数量相符" : "未确认"),
    );
  if (v.native)
    cols.push(
      field("板图 DRC", v.native === "error" ? "未完成" : "未通过"),
      field("标记开关", v.classified),
      field("元件总数", v.placed),
    );
  if (v.drc)
    cols.push(field("未连通项", v.drc.unconnected), field("DRC 错误", v.drc.severity.error ?? 0));
  const e = packet?.source.evidence;
  const locator: string[] = [];
  if (e?.selector) locator.push(field("选择路径", e.selector));
  if (e?.files) for (const k of Object.keys(e.files)) locator.push(field("原件", k));
  if (e?.claims)
    for (const [k, entries] of Object.entries<any>(e.claims)) {
      if (!Array.isArray(entries)) continue;
      const values = [...new Set(entries.map((f: Row) => f.locator).filter(Boolean))];
      if (values.length) locator.push(field(tags[k] ?? k, values.join("、")));
    }
  if (e?.interfaces) locator.push(field("对照视图", e.interfaces.join(" / ")));
  if (e?.rows?.length) locator.push(field("日志行号", e.rows.map((r: Row) => r.line).join("、")));
  const scope = logs.structured.scopeReview.includes(id);
  return `<div class="sources"><section><h3>材料与位置</h3>
 <p class="links">${sourceLink(m.source)} ${v.log ? sourceLink(v.log.origin, v.log.complete ? "配对日志" : "配对日志 · 仅核前缀") : ""}</p>
 <dl>${cols.concat(locator).join("")}</dl></section>
 <section>${scope ? '<div class="notice"><b>独立复核发现观察范围不同</b><p>作业分配条目与单节点硬件探针之间存在额外日志。首次判断仍保留，需重新界定同一作业的观察范围。</p></div>' : ""}
 ${r?.note ? `<h3>机器辅助复核</h3><p>${s(r.note)}</p>${r.position ? `<p class="caption">${s(r.position)}</p>` : ""}` : ""}
 <h3>版本依据</h3>${seal("原件", m.seal)}${seal("运行日志", v.log?.seal)}
 ${seal("提取器", packet?.source.lineage.extractor)}${seal("事实", packet?.source.lineage.facts)}${seal("任务", packet?.contract.digest)}${seal("优选方案", packet?.assessments.best.candidate)}
 </section></div>`;
}

function guidance(row: Row) {
  const who = s(scenario(row.target)),
    event = s(scenario(row.case)),
    label = s(units[row.unit]);
  const fail = row.status === "fail";
  const gap = fmt(Math.abs(row.margin));
  const needs: Record<string, string> = {
    one_per_row: "同帧内的重复接点需拆到其他帧，再核对列占用。",
    one_per_column: "将共用同一列的接点错开，并复核行占用。",
    all_contacts: "逐项对照来源中的接点顺序。",
    package_separation: "同一节点的所有接入必须落在不同叶交换机。",
    no_empty_leaf: "每台叶交换机至少要有一条接入。",
    leaf_ports: "合计下行与上行端口后再与单台上限比较。",
    spine_ports: "一台脊交换机对组内各叶交换机各需一个端口。",
    surviving_cut: "最忙叶的下行数不得超过失去一台脊交换机后的上行数。",
    node_balance: "所有组型按份数展开后，节点合计须与资料相符。",
    power_balance: "所有在役路径的功率之和须与 IT 总负荷相符。",
    train_capacity: "逐柜核对常用和备用路径，转供仍按整柜计量。",
    bay_count: "核对可安装位置与模块总数。",
    heat_duty: "按实际配置扣除退出模块，再与分配热负荷比较。",
    detect_loss: "没有测点报警的故障无法与健康态区分。",
    isolate_loss: "两个故障即使都能报警，也需要不同的报警组合。",
  };
  return `<div class="check-title"><div>${outcome(row.status)}<h3>${s(rules[row.rule])}</h3></div></div><p class="check-location">${who} · ${event}</p>
 <dl class="values">${field("实算", fmt(row.value) + " " + label)}${field("上限", fmt(row.limit) + " " + label)}<div class="pair ${fail ? "negative" : "valid"}"><dt>${fail ? "超限" : "余量"}</dt><dd>${gap} ${label}</dd></div></dl>
 <p class="caption">${needs[row.rule] ?? ""}</p>`;
}

function calculation(p: Row) {
  const a = p.assessments,
    b = p.proof;
  return `<div class="sources"><section><h3>核算步骤</h3><ol>${p.calculations.map((v: string) => `<li>${s(v)}</li>`).join("")}</ol></section>
 <section><h3>方案比较</h3><div class="scroll"><table><thead><tr><th>方案</th><th>硬约束</th><th>${family[p.family][1]}</th></tr></thead>
 <tbody>${Object.entries(variants)
   .map(
     ([k, label]) =>
       `<tr><th>${label}</th><td>${outcome(a[k]?.status ?? p.program.status)}</td><td>${fmt(a[k]?.quality?.value)}</td></tr>`,
   )
   .join("")}</tbody></table></div>
 <p class="caption">${s(book.dictionary.proofs[b.method])}得到下界 ${fmt(b.lower)} ${family[p.family][2]}。未通过硬约束的方案不排名。</p></section></div>`;
}

export async function library(root: HTMLElement, args: string[]) {
  const code = Object.hasOwn(subjects, args[0]) ? args[0] : "R01";
  const meta = subjects[code];
  const offered: string[] = meta.tasks;
  const kind = offered.includes(args[1])
    ? args[1]
    : (offered.find((v) => !v.startsWith("diagnose")) ?? offered[0]);
  const key = code + "/" + kind;
  const crumb = `<div class="trail"><a href="#${s(pathBack(code))}">${icon("back", 16)}资料目录</a><span>/</span><span>${s(descriptions[codeGroup(code)])}</span>${related(code)}</div>`;
  const header = `<header class="job-head"><div><div class="head-meta"><code>${code}</code>${s(language[meta.kind])} ${outcome(meta.disposition)}</div><h1>${s(meta.label)}</h1></div>
  <div class="buttons">${sourceLink(meta.source)}${kind ? `<button class="button primary" id="save" disabled>${icon("export", 16)}下载复核包</button>` : ""}</div></header>`;
  const pane = document.createElement("div");
  pane.className = "page lab";
  root.replaceChildren(pane);
  pane.innerHTML = crumb + header + `<div id="study-pane"></div>`;
  const host = get("#study-pane", pane);
  if (!kind) {
    host.innerHTML = `<div class="notice blocked"><b>未生成独立任务</b>${meta.blockers.map((v: string) => `<p>${s(labelIssue(v))}</p>`).join("")}</div><article class="panel full section-pad">${basis(code)}</article>`;
    return;
  }
  let bundle: Row;
  try {
    bundle = await getTask(key);
  } catch (e) {
    outputError(host, e);
    return;
  }
  if (!pane.isConnected) return;
  const data = bundle.data;
  const variantsHere = Object.fromEntries(
    Object.entries(variants).filter(([k]) => k === "program" || data.assessments[k]),
  );
  const activeKind = data.family;
  const info = family[activeKind];
  pane.dataset.review = key;
  const preferred = Object.hasOwn(variantsHere, args[2]) ? args[2] : "best";
  let mode = preferred;
  let focus = 0;
  let state = "";
  let filterFailed = false;
  let low = ["objects", "sheet", "calc", "evidence"].includes(args[3]) ? args[3] : "checks";
  let atObject = -1;
  let page = 0;
  const save = get<HTMLButtonElement>("#save", pane);
  save.disabled = false;
  save.onclick = () => {
    download(bundle.bytes, key.replace("/", "-") + ".zip", "application/zip");
    alertUser("复核包已发起下载，含优选方案、对照与原件位置。");
  };
  const stateData = () => data.assessments[mode];
  const checks = (): Row[] => stateData()?.checks ?? [];
  const viewOptions = () =>
    stateData() && !stateData().issue ? choices(data, mode) : { label: "", choices: {}, start: "" };
  const setVersion = (v: string) => {
    mode = v;
    const r = stateData();
    focus = r ? mainKey(r) : 0;
    filterFailed = r?.status === "fail" && r?.checks?.length > 0;
    page = 0;
    atObject = -1;
    const opts = viewOptions();
    const target = r?.checks[focus];
    const wanted = target?.status === "fail" ? mapState(target, data) : null;
    state = wanted && Object.hasOwn(opts.choices, wanted) ? wanted : opts.start;
    if (r && target?.status === "pass" && state) {
      const ids = (r.checks as Row[]).flatMap((c, i) => (mapState(c, data) === state ? [i] : []));
      const tight = (c: Row) =>
        c.rule === "train_capacity"
          ? c.limit > 0
          : c.rule === "surviving_cut" || c.rule === "heat_duty";
      const relevant = ids
        .filter((i) => tight(r.checks[i]))
        .sort((a, b) => r.checks[a].margin - r.checks[b].margin);
      focus = relevant[0] ?? ids[0] ?? focus;
      page = Math.floor(focus / 15);
    }
  };
  setVersion(mode);
  const tabs = offered
    .map(
      (v) =>
        `<a href="#library/${code}/${s(v)}" ${kind === v ? 'aria-current="page"' : ""}>${s(kindName(code + "/" + v))}</a>`,
    )
    .join("");
  const warning =
    meta.kind === "board"
      ? `<div class="notice">板级 DRC ${meta.details.native === "error" ? "未完成" : "未通过"}。此处只检查声明接点的逻辑排程。</div>`
      : meta.kind === "structured"
        ? `<div class="notice">按提交清单中的硬件计数建立网络练习。${s(labelIssue(meta.details.comparison))}。</div>`
        : "";
  host.innerHTML = `<nav aria-label="当前资料的任务" class="task-nav">${tabs}</nav>${warning}
 <section class="panel engineering"><div class="compare"><div class="compare-options">${toggles("solution", variantsHere, mode, "查看方案")}</div><div id="score" aria-live="polite"></div></div>
 <div class="engineering-body"><section class="picture"><div id="scene"></div></section><aside class="point" id="point" aria-live="polite"></aside></div></section>
 <div class="scope">${s(info[3])} ${key !== data.equivalent ? jump("library/" + data.equivalent, "同类代表 " + data.equivalent) : ""}</div>
 <section class="panel detail-zone"><div class="bottom-nav">${toggles("deck", { checks: "逐项校核", objects: "优选清单", calc: "计算书", evidence: "来源", sheet: "图纸" }, low, "工程记录")}</div><div id="info"></div></section>`;
  const go = (i: number, sync = true) => {
    const current = checks()[i];
    if (!current) return;
    focus = i;
    const candidate = mapState(current, data);
    if (sync && candidate && Object.hasOwn(viewOptions().choices, candidate)) state = candidate;
    if (filterFailed && current.status !== "fail") filterFailed = false;
    page = Math.floor(Math.max(0, visible().indexOf(i)) / 15);
  };
  const visible = () =>
    checks().flatMap((c, i) => (filterFailed && c.status !== "fail" ? [] : [i]));

  const updatePanel = () => {
    const report = stateData(),
      rows = checks(),
      row = rows[focus];
    const scene = drawDiagram(data, mode, state, focus);
    const failures = rows.flatMap((r, i) => (r.status === "fail" ? [i] : []));
    const title = report?.quality
      ? info[1] + " " + fmt(report.quality.value) + " " + info[2]
      : rows.length
        ? failures.length + " 项违反"
        : "未得到完整校核";
    get("#score", host).innerHTML =
      outcome(report?.status ?? data.program.status) + `<b>${s(title)}</b>`;
    all("[data-solution]", host).forEach((n) =>
      n.setAttribute("aria-pressed", String(n.dataset.solution === mode)),
    );
    const area = get("#scene", host);
    const prev = get(".grid-scroll", area)?.scrollLeft;
    area.innerHTML = `<div class="panel-header"><h2>${s(scene.title)}</h2>${selectState(viewOptions(), state)}</div>${scene.content}<p class="chart-note">${s(scene.note)}</p>`;
    if (prev && get(".grid-scroll", area)) get(".grid-scroll", area).scrollLeft = prev;
    const source = mode === "best" && atObject !== -1 ? data.schedule[atObject] : null;
    const seen =
      row && mode === "best"
        ? data.schedule.flatMap((r: Row[], i: number) => ((r[7] as any).includes(focus) ? [i] : []))
        : [];
    const attached = seen.length
      ? `<div class="related-items"><span class="kicker">关联清单 · ${seen.length}</span><div>${seen
          .slice(0, 6)
          .map((i: number) => `<button data-show-obj="${i}">${s(data.schedule[i][0])}</button>`)
          .join(
            "",
          )}${seen.length > 6 ? `<button data-more="all" aria-label="查看全部关联清单">+${seen.length - 6}</button>` : ""}</div></div>`
      : "";
    const object = source
      ? `<div class="selected-object"><b>${s(source[0] + " · " + source[1])}</b><p>${s(source[4])} · ${s(source[5])}</p></div>`
      : "";
    const failureAt = failures.find((i) => i > focus) ?? failures[0];
    const point = get("#point", host);
    point.innerHTML = row
      ? `<div class="mini-head"><span class="kicker">判据 ${slot(focus)} / ${rows.length}</span>${failures.length ? `<button class="link" data-next="${failureAt}">${failures.length === 1 ? "定位违反项" : "下一违反项"}${icon("right", 14)}</button>` : ""}</div>${guidance(row)}${object}${attached}`
      : `<h3>${s(variants[mode])}</h3><p>${s(report?.issue ?? "该程序未能输出完整的数字设计，缺少可供核算的方案。")}</p>`;
    const changeCondition = (v: string, restore: string) => {
      state = v;
      atObject = -1;
      const ids = rows.flatMap((r, i) => (mapState(r, data) === state ? [i] : []));
      const idx =
        ids.find((i) => rows[i].status === "fail") ??
        ids.find((i) => rows[i].rule === "train_capacity" && rows[i].limit > 0) ??
        ids[0];
      if (idx !== undefined) go(idx, false);
      update();
      get(restore, host)?.focus({ preventScroll: true });
    };
    const sel = get<HTMLSelectElement>("#condition", area);
    if (sel) sel.onchange = () => changeCondition(sel.value, "#condition");
    attach(area, "step", (v, el) =>
      changeCondition(v, `[aria-label="${el.getAttribute("aria-label")}"]`),
    );
    attach(area, "focus", (id, el) => {
      const btn = all("[data-focus]", area).indexOf(el);
      atObject = mode === "best" ? Number(el.dataset.rack ?? el.dataset.keypoint ?? -1) : -1;
      go(Number(id));
      update();
      if (el.dataset.rack || el.dataset.keypoint || el.dataset.lane) {
        get("#point", host).insertAdjacentHTML(
          "beforeend",
          `<p class="caption picked-label">${s(el.title)}</p>`,
        );
      }
      all("[data-focus]", area)[btn]?.focus({ preventScroll: true });
    });
    attach(point, "next", (v) => {
      atObject = -1;
      go(Number(v));
      update();
      get("[data-next]", host)?.focus({ preventScroll: true });
    });
    attach(point, "show-obj", (v) => {
      atObject = Number(v);
      low = "objects";
      page = Math.floor(atObject / 15);
      update();
      get(".detail-zone", host).scrollIntoView({ block: "start" });
      get(`[data-obj="${atObject}"]`, host)?.focus({ preventScroll: true });
    });
    attach(point, "more", () => {
      atObject = -1;
      low = "objects";
      page = 0;
      updateBottom();
      get(".detail-zone", host).scrollIntoView({ block: "start" });
    });
  };
  const updateBottom = () => {
    const box = get("#info", host);
    const checksTab = low === "checks";
    all("[data-deck]", host).forEach((n) =>
      n.setAttribute("aria-pressed", String(n.dataset.deck === low)),
    );
    const linkFile = (name: string, label: string) =>
      `<button class="button" data-save="${s(name)}">${icon("export", 15)}${s(label)}</button>`;
    if (low === "calc") {
      box.innerHTML =
        calculation(data) +
        `<div class="sheet-tools">${linkFile("calculation.md", "下载计算书")}</div>`;
    } else if (low === "evidence") box.innerHTML = basis(code, data);
    else if (low === "sheet") {
      const convert = (buf: Uint8Array) => {
        const r = new FileReader();
        r.onload = () => {
          const el = get<HTMLImageElement>("#plot-sheet", box);
          if (el) el.src = String(r.result);
        };
        r.readAsDataURL(new Blob([buf.slice().buffer], { type: "image/svg+xml" }));
      };
      box.innerHTML = `<div class="sheet-tools">优选方案 · ${s(info[0])} ${linkFile("sheet.svg", "下载矢量图")}</div><img alt="${s(info[0])}方案图" class="sheet" id="plot-sheet">`;
      convert(bundle.files["sheet.svg"]);
    } else {
      const indexes = checksTab ? visible() : data.schedule.map((_: Row, i: number) => i);
      page = Math.max(0, Math.min(page, Math.ceil(indexes.length / 15) - 1));
      const block = indexes.slice(page * 15, (page + 1) * 15);
      const rows = block
        .map((i: number) => {
          if (checksTab) {
            const x = checks()[i];
            return `<tr data-check="${i}" class="${i === focus ? "selected" : ""}"><th><button class="link">${slot(i)} · ${s(rules[x.rule])}</button></th><td>${rowLabel(x)}</td><td>${fmt(x.value)}</td><td>${fmt(x.limit)}</td><td>${fmt(x.margin)}</td><td>${s(units[x.unit])}</td><td>${outcome(x.status)}</td></tr>`;
          }
          const entry = data.schedule[i];
          return `<tr class="${i === atObject ? "selected" : ""} ${mode === "best" && entry[7].includes(focus) ? "bound" : ""}"><th><button class="link" data-obj="${i}">${s(entry[0])} · ${s(entry[1])}</button></th><td>${s(entry[2] + " " + entry[3])}</td><td>${s(entry[4])}</td><td>${s(entry[5])}</td><td>${s(entry[6])}</td><td><div class="check-refs">${entry[7].map((n: number) => `<button class="link" data-reference="${n}" data-item="${i}">${slot(n)}</button>`).join("")}</div></td></tr>`;
        })
        .join("");
      const noData = !indexes.length
        ? `<p class="blank">${checksTab && checks().length ? "当前方案没有违反项" : "该方案没有可核对的数值记录"}</p>`
        : "";
      const more =
        indexes.length > 15
          ? `<div class="pager"><button class="button" data-more-row="-1" ${page === 0 ? "disabled" : ""}>上一页</button><span>${page + 1} / ${Math.ceil(indexes.length / 15)}</span><button class="button" data-more-row="1" ${(page + 1) * 15 >= indexes.length ? "disabled" : ""}>下一页</button></div>`
          : "";
      box.innerHTML = `<div class="bar-title"><b>${checksTab ? variants[mode] + " · 记录" : "优选方案 · 对象"} ${indexes.length}</b>${checksTab ? `<label class="check-label"><input id="errors-only" type="checkbox" ${filterFailed ? "checked" : ""}>只看违反项</label>` : linkFile("schedule.csv", "下载清单")}</div>
     ${indexes.length ? `<div class="scroll" tabindex="0" role="region" aria-label="${checksTab ? "逐项校核" : "对象清单"}"><table><thead><tr>${(checksTab ? ["判据", "对象与工况", "实算", "上限", "余量", "单位", "状态"] : ["对象", "数量", "位置或容量", "安排或另一端", "字段", "校核号"]).map((t) => "<th>" + t + "</th>").join("")}</tr></thead><tbody>${rows}</tbody></table></div>` : noData}
     ${more}`;
      const toggle = get<HTMLInputElement>("#errors-only", box);
      if (toggle)
        toggle.onchange = () => {
          filterFailed = toggle.checked;
          page = 0;
          updateBottom();
          get("#errors-only", box).focus({ preventScroll: true });
        };
      const focusCheck = (idx: number) => {
        go(idx);
        update();
        const active = get(".point", host);
        if (innerWidth < 850) active.scrollIntoView({ block: "start" });
        else get(".engineering", host).scrollIntoView({ block: "start" });
        active.tabIndex = -1;
        active.focus({ preventScroll: true });
      };
      attach(box, "check", (v) => {
        atObject = -1;
        focusCheck(Number(v));
      });
      attach(box, "obj", (v) => {
        setVersion("best");
        atObject = Number(v);
        const refs: number[] = data.schedule[atObject][7];
        focusCheck(refs.find((i) => !!mapState(checks()[i], data)) ?? refs[0]);
      });
      attach(box, "reference", (v, b) => {
        setVersion("best");
        atObject = Number(b.dataset.item);
        focusCheck(Number(v));
      });
      attach(box, "more-row", (v) => {
        page += Number(v);
        updateBottom();
        get(".detail-zone", host).scrollIntoView({ block: "start" });
      });
    }
    attach(box, "save", (v) => download(bundle.files[v], key.replace("/", "-") + "-" + v));
  };
  const update = () => {
    updatePanel();
    updateBottom();
  };
  attach(host, "solution", (v) => {
    setVersion(v);
    low = "checks";
    update();
    history.replaceState(null, "", "#library/" + key + "/" + v);
  });
  attach(host, "deck", (v) => {
    low = v;
    history.replaceState(null, "", "#library/" + key + "/" + mode + "/" + low);
    page = v === "checks" ? Math.floor(Math.max(0, visible().indexOf(focus)) / 15) : 0;
    updateBottom();
  });
  update();
}
