import {
  type Row,
  s,
  fmt,
  logs,
  exchange,
  get,
  all,
  attach,
  alertUser,
  outcome,
  icon,
  hero,
  download,
  physical,
  unpack,
  toggles,
} from "./base";
import { filterBox } from "./catalog";
import { CadScene, layers, type ViewState } from "./render";
import { probe } from "./traces";

function rollup(rows: Row[]) {
  return ["fail", "error", "indeterminate", "pass"]
    .map((k) => {
      const n = rows.filter((q) => q.status === k).length;
      return n ? `<span>${outcome(k)} <b>${n}</b></span>` : "";
    })
    .join("");
}
const name = (s: string, m: Row) => {
  const k = m.keyData?.[s];
  return k
    ? s + " · " + k.name
    : ((
        {
          PLATE: "定位板",
          PCB: "电路板",
          CASE: "壳体底板",
          MCU: "主控",
          PLANT: "供液系统",
        } as Record<string, string>
      )[s] ?? s);
};
const number = (n: number, unit: string) => (n == null ? "—" : fmt(n, 4) + " " + s(unit));
const field = (k: string, v: string) => `<div class="pair"><dt>${s(k)}</dt><dd>${v}</dd></div>`;
const slider = (k: string, label: string, val: number, max = 100) =>
  `<label class="scrub"><span>${label}</span><input type="range" id="${k}" min="0" max="${max}" value="${val}"><output for="${k}">${val}%</output></label>`;
const control = (id: string, label: string, shape = "") =>
  `<button class="button" id="${id}">${shape ? icon(shape, 15) : ""}${label}</button>`;
const bool = (id: string, label: string) =>
  `<label class="check-label"><input type="checkbox" id="${id}">${label}</label>`;
const showDim = (arr: number[]) => arr.map((x) => fmt(x, 3)).join(" × ") + " mm";
function evidence(row: Row, other: Row | undefined) {
  const name = `${s(row.rule)} · ${s(row.case)}`;
  const change = other?.value != null && row.value != null ? row.value - other.value : null;
  const total =
    field("计算值", number(row.value, row.unit)) +
    field("判据", row.limit == null ? "—" : s(row.op) + " " + number(row.limit, row.unit));
  const prev = other ? field("对照值", number(other.value, other.unit)) : "";
  return `<div class="check-title"><div>${outcome(row.status)}<h3>${s(row.title)}</h3></div></div>
 <div class="check-location">${name} · ${s(row.basis)}</div><dl class="values">${total}
 ${field("余量", number(row.margin, row.unit))}${field("不确定度", number(row.uncertainty, row.unit))}
 ${prev}${change == null ? "" : field("相对对照", number(change, row.unit))}</dl>
 ${row.reason ? `<p class="caption">${s(row.reason)}</p>` : ""}`;
}
function plan(host: HTMLElement, m: Row, view: ViewState) {
  const boxes = m.boxes.filter(
    (v: Row) => !view.hidden.has(v.layer) && (!view.isolate || v.target === view.selected),
  );
  const coords = (r: Row) => r.center_mm;
  const low = (i: number) => Math.min(...m.boxes.map((b: Row) => coords(b)[i] - b.size_mm[i] / 2));
  const high = (i: number) => Math.max(...m.boxes.map((b: Row) => coords(b)[i] + b.size_mm[i] / 2));
  const w = high(0) - low(0),
    h = high(1) - low(1);
  const pad = w * 0.03;
  host.innerHTML = `<svg class="flat" role="img" aria-label="平面包络投影" viewBox="${-pad} ${-pad} ${w + 2 * pad} ${h + 2 * pad}">${boxes
    .map((v: Row) => {
      const x = coords(v)[0] - low(0),
        y = m.keyData ? coords(v)[1] - low(1) : high(1) - coords(v)[1];
      const [dx, dy] = v.size_mm;
      return `<rect x="${x - dx / 2}" y="${y - dy / 2}" width="${dx}" height="${dy}" fill="${layers[v.layer][1]}" fill-opacity=".82" stroke="${v.target === view.selected ? "var(--hot)" : "var(--dim)"}" stroke-width="${v.target === view.selected ? 3 : 1}" vector-effect="non-scaling-stroke"/>`;
    })
    .join("")}</svg>`;
}

export function assembly(root: HTMLElement, args: string[]) {
  const key = args[0] !== "facility",
    failure = args[1] === "negative";
  const asset = key ? "board" : "facility";
  const rev = (key ? 0 : 1) + (failure ? 2 : 0);
  const m = logs.regressions[rev],
    other = logs.regressions[rev ^ 2];
  const names = Object.keys(m.parts);
  const groups = [...new Set<string>(m.boxes.map((b: Row) => b.layer))];
  const rows: Row[] = m.checks;
  const first =
    rows.find((r) => r.status === "fail") ??
    rows.find((r) => r.rule === (key ? "K-STRIKE" : "A-PEAK") && (key || r.case === "B1")) ??
    rows[0];
  const view: ViewState = {
    selected: first.target,
    hidden: new Set(),
    isolate: false,
    transparent: false,
    explode: 0,
    section: 100,
    press: 0,
  };
  let mode = first.case in (m.conditions ?? {}) ? first.case : "A1";
  let picked = rows.indexOf(first);
  let inspector = "checks";
  let sheet = m.parts[first.target].sheets[0] ?? Object.keys(m.sheets)[0];
  let failures = failure;
  let viewing = false,
    disposed = false;
  let stage: CadScene | undefined,
    stop = () => {};
  let stamp = 0;
  const route = (kind: string, neg: boolean) => "#assembly/" + kind + (neg ? "/negative" : "");
  const metric = key
    ? field("名义键位", String(Object.keys(m.keyData).length)) +
      field("最小触底净距", number(m.metrics.min_bottom_mm, "mm"))
    : field("IT 负荷", number(m.metrics.it_kw, "kW")) +
      field("有效储水量", number(m.metrics.tank_l, "L"));
  const tools = `<div class="buttons">${!failure ? control("exchange", key ? "下载 PCB 与定位板" : "下载 IFC", "export") : ""}${control("report", "复核记录", "export")}</div>`;
  const domain = { board: "键盘装配", facility: "机房系统" };
  const unavailable = `<p class="caption">此对象只有清单与判据记录，没有独立的可见几何体。</p>`;
  root.innerHTML = `<div class="page model">
 ${hero("回归算例 · " + (key ? "离散制造" : "设施工程"), m.scope, key ? "从按键行程追溯到零件、装配间隙和触发判据。" : "从供电路径追溯到机柜、冷源重启和供液温度。", tools)}
 <div class="model-head"><nav class="task-nav" aria-label="回归领域">${Object.entries(domain)
   .map(
     ([id, label]) =>
       `<a href="${route(id, failure)}" ${id === asset ? 'aria-current="page"' : ""}>${label}</a>`,
   )
   .join("")}</nav>
 <div class="buttons">${[false, true].map((x) => `<a class="button ${x === failure ? "primary" : ""}" href="${route(asset, x)}" ${x === failure ? 'aria-current="page"' : ""}>${x ? "缺陷方案" : "修订方案"}</a>`).join("")}</div></div>
 <article class="panel assembly">
 <div class="compare"><div id="views" class="buttons">${control("home", "轴测", "cube")}${control("top", "俯视")}${control("front", "正视")}${control("back", "底面")}${control("center", "局部放大", "search")}${control("reset", "复位", "restart")}</div>
 <div class="summary-row">${rollup(rows)}</div></div>
 <div class="engineering-body">
 <div class="picture">
 <div class="stage" id="space"></div><div class="visual-key" id="visual-key"></div>
 <div id="tools3d">
 <div class="sliders">${slider("unfold", key ? "分解" : "分层", 0)}${slider("sweep", "剖切", 100)}</div>
 <div class="layers">${groups.map((k) => `<label><input type="checkbox" checked data-layer="${s(k)}"><i class="dot" style="background:${layers[k][1]}"></i>${layers[k][0]}</label>`).join("")}</div>
 <div class="cutline">${bool("solo", "隔离所选对象")}${bool("clear", "其他对象透明")}
 ${key && !failure ? control("native", "查看 KiCad 实体", "cube") : ""}</div>
 </div><p class="caption" id="geometry-caption"></p>
 </div><aside class="point">
 <div class="mini-head"><label for="object">选中对象</label>${filterBox("选中对象", "object", Object.fromEntries(names.map((k) => [k, name(k, m)])), view.selected)}</div>
 <div id="details" aria-live="polite"></div></aside>
 </div></article>
 <div class="study-grid trace-grid">
 <section id="replay" class="panel section-pad"></section>
 <section class="panel section-pad"><div class="kicker">${key ? "配合与加工" : "负荷与热工"}</div><h2>算例边界</h2><dl class="totals">${metric}</dl>
 <div class="assume">${m.assumptions
   .slice(0, 2)
   .map((a: string) => `<p>${s(a)}</p>`)
   .join("")}</div>
 ${m.sequence ? `<ol class="sequence">${m.sequence.map((x: string) => `<li>${s(x)}</li>`).join("")}</ol>` : ""}
 <details><summary>输入、假设与交换文件</summary>
 <div class="assume">${m.assumptions
   .slice(2)
   .map((a: string) => `<p>${s(a)}</p>`)
   .join("")}</div>
 ${failure ? `<p>交换模型仅随修订方案附带。</p>` : `<p>${key ? `KiCad STEP 板体读回厚度 ${fmt(exchange.board.pcb_step_body_mm, 3)} mm，设计名义 ${fmt(exchange.board.nominal_pcb_mm, 3)} mm。定位板 DXF 闭环 ${exchange.plate.dxf_closed} 个。` : `${s(exchange.schema)} · 几何回读 ${exchange.bodies} 个，连接关系验证 ${exchange.connections} 项。`}</p>`}
 <div class="seal"><span>设计输入</span><code>${s(m.source)}</code></div><div class="seal"><span>报告</span><code>${s(m.digest)}</code></div></details>
 </section></div>
 <section class="panel detail-zone">
 <div class="bottom-nav">${toggles("record", { checks: "校核记录", bom: "材料清单", drawing: "关联图纸", geometry: "几何包络" }, inspector, "对象与证据")}</div>
 <div id="records"></div></section></div>`;
  const el = <T extends HTMLElement = HTMLElement>(id: string) => get<T>("#" + id, root);
  const resetControls = () => {
    view.hidden.clear();
    view.isolate = false;
    view.transparent = false;
    view.explode = 0;
    view.section = 100;
    all<HTMLInputElement>("[data-layer]", root).forEach((n) => (n.checked = true));
    el<HTMLInputElement>("clear").checked = false;
    el<HTMLInputElement>("solo").checked = false;
    for (const [k, n] of [
      ["unfold", 0],
      ["sweep", 100],
    ] as const) {
      el<HTMLInputElement>(k).value = String(n);
      get("output[for=" + k + "]", root).textContent = n + "%";
    }
  };
  const draw = () => {
    if (disposed || viewing) return;
    const scope = m.parts[view.selected];
    if (stage) stage.update(view);
    else plan(el("space"), m, view);
    const visible = m.boxes.filter(
      (b: Row) => !view.hidden.has(b.layer) && (!view.isolate || b.target === view.selected),
    );
    const active = visible.some((b: Row) => b.target === view.selected);
    const title = !stage
      ? "平面投影 · WebGL 不可用"
      : key
        ? "装配包络 · mm"
        : "设备包络与管束中心线 · mm";
    const note = !visible.length
      ? "所有图层已隐藏"
      : scope.geometry.length && !active
        ? "选中对象已隐藏"
        : name(view.selected, m);
    el("visual-key").innerHTML = `<span>${title}</span><b>${s(note)}</b>`;
    el<HTMLButtonElement>("center").disabled = !active || !stage;
    el<HTMLInputElement>("solo").disabled = !scope.geometry.length;
    el("geometry-caption").textContent = key
      ? "键帽按外包络圆角显示。键帽下移采用名义行程，按底板左上角基准投影。"
      : "管束截面和轴向路径取自几何记录。分层间隔仅用于观察交叉位置。";
  };

  const table = (headers: string[], body: string, label: string) =>
    `<div class="scroll" tabindex="0" role="region" aria-label="${label}"><table class="dense"><thead><tr>${headers.map((k) => `<th>${k}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`;
  const recordArea = el("records");
  const pickObject = (k: string, idx?: number, focus = false) => {
    if (viewing) exitNative();
    const old = view.selected;
    view.selected = k;
    if (old !== k) view.press = 0;
    const part = m.parts[k];
    for (const i of part.geometry) {
      const group = m.boxes[i].layer;
      view.hidden.delete(group);
      get<HTMLInputElement>('[data-layer="' + group + '"]', root).checked = true;
    }
    if (view.isolate && !part.geometry.length) {
      view.isolate = false;
      el<HTMLInputElement>("solo").checked = false;
    }
    const ids: number[] = part.checks;
    picked =
      idx ??
      ids.find((i) => rows[i].status === "fail" && rows[i].case === mode) ??
      ids.find((i) => rows[i].status === "fail") ??
      ids.find((i) => rows[i].case === mode) ??
      ids[0] ??
      -1;
    const check = rows[picked];
    if (check?.case in (m.conditions ?? {})) mode = check.case;
    if (!part.sheets.includes(sheet)) sheet = part.sheets[0] ?? Object.keys(m.sheets)[0];
    refresh();
    if (focus) {
      el("object").focus({ preventScroll: true });
      get(".assembly", root).scrollIntoView({ block: "start" });
    }
  };
  function recs() {
    all("[data-record]", root).forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.record === inspector)),
    );
    if (inspector === "drawing") {
      const sheets = m.parts[view.selected].sheets;
      if (!sheets.length) {
        recordArea.innerHTML = `<p>此对象未关联图纸。</p>`;
        return;
      }
      recordArea.innerHTML = `<div class="sheet-tools">${toggles("sheet", Object.fromEntries(sheets.map((k: string) => [k, k.split(".")[0]])), sheet, "图号")}${control("download-sheet", "下载 SVG", "export")}</div>
    <img class="sheet" alt="${s(sheet)} · ${s(m.scope)}" src="data:image/svg+xml;base64,${m.sheets[sheet]}">`;
      attach(recordArea, "sheet", (k) => {
        sheet = k;
        recs();
        get("[data-sheet='" + k + "']", recordArea).focus({ preventScroll: true });
      });
      el("download-sheet").onclick = () =>
        download(unpack(m.sheets[sheet]), m.name + "-" + sheet, "image/svg+xml");
      return;
    }
    if (inspector === "checks") {
      const show = rows
        .map<Row>((r, i) => ({ ...r, i }))
        .filter((r) => !failures || r.status !== "pass");
      const body = show
        .map(
          (r) =>
            `<tr class="${r.i === picked ? "selected" : r.target === view.selected ? "bound" : ""}"><th><button class="link" data-test="${r.i}">${s(r.title)}</button></th><td>${s(r.target)}</td><td>${s(r.case)}</td><td>${number(r.value, r.unit)}</td><td>${r.limit == null ? "—" : s(r.op) + " " + number(r.limit, r.unit)}</td><td>${number(r.margin, r.unit)}</td><td>${outcome(r.status)}</td></tr>`,
        )
        .join("");
      recordArea.innerHTML =
        `<div class="bar-title"><h3>${show.length} 项校核</h3><label class="check-label"><input type="checkbox" id="issues" ${failures ? "checked" : ""}>仅看问题</label></div>` +
        (body
          ? table(["判据", "对象", "工况", "实算", "要求", "余量", "结果"], body, "校核记录")
          : '<p class="blank">当前方案没有未通过或待核事项。</p>');
      el<HTMLInputElement>("issues").onchange = () => {
        failures = !failures;
        recs();
        el("issues").focus({ preventScroll: true });
      };
      attach(recordArea, "test", (v) => {
        const i = Number(v);
        pickObject(rows[i].target, i, true);
      });
    } else {
      const bom = inspector === "bom";
      const body = (bom ? m.bom : m.boxes)
        .map(
          (r: Row) =>
            `<tr class="${r.target === view.selected ? "selected" : ""}"><th><button class="link" data-part="${s(r.target)}">${s(name(r.target, m))}</button></th>${bom ? `<td>${s(r.part)}</td><td>${number(r.quantity, r.unit)}</td><td>${fmt(r.unit_cost, 3)}</td><td>${fmt(r.cost, 3)}</td>` : `<td>${layers[r.layer][0]}</td><td>${r.center_mm.map((v: number) => fmt(v, 3)).join(" / ")}</td><td>${showDim(r.size_mm)}</td>`}</tr>`,
        )
        .join("");
      recordArea.innerHTML = table(
        bom
          ? ["对象", "零件", "用量", "假设单价 / 元", "合计 / 元"]
          : ["对象", "图层", "原始中心坐标 / mm", "包络尺寸"],
        body,
        bom ? "材料清单" : "几何包络",
      );
      attach(recordArea, "part", (v) => pickObject(v, undefined, true));
    }
  }
  function refresh() {
    stop();
    el<HTMLSelectElement>("object").value = view.selected;
    const part = m.parts[view.selected];
    const row = rows[picked];
    const has = part.geometry.length > 0;
    const group: number[] = part.checks;
    const related = other.checks.filter(
      (c: Row) =>
        row &&
        c.target === row.target &&
        c.case === row.case &&
        c.rule === row.rule &&
        c.unit === row.unit,
    );
    const same = rows.filter(
      (c) =>
        row &&
        c.target === row.target &&
        c.case === row.case &&
        c.rule === row.rule &&
        c.unit === row.unit,
    );
    const compare = related.length === 1 && same.length === 1 ? related[0] : undefined;
    const nextProblem = rows.findIndex((item, i) => i > picked && item.status !== "pass");
    const firstProblem = rows.findIndex((r) => r.status !== "pass");
    el("details").innerHTML =
      `<div class="object-stats">${part.geometry.length} 个几何体 · ${part.bom.length} 条用料 · ${group.length} 项校核</div>
   ${has ? "" : unavailable}
   ${row ? evidence(row, compare) : '<p class="caption">此对象没有直接绑定的判据。</p>'}
   <div class="buttons">${group.length > 1 ? control("another", "下一判据", "right") : ""}${firstProblem >= 0 ? control("bad", "下一问题", "audit") : ""}</div>
   ${
     part.bom.length
       ? `<div class="subparts"><div class="kicker">关联材料</div>
   ${part.bom.map((i: number) => `<button data-material="${i}"><b>${s(m.bom[i].part)}</b>${number(m.bom[i].quantity, m.bom[i].unit)} ${icon("right", 14)}</button>`).join("")}</div>`
       : ""
   }
   <p class="caption">${compare ? "对照取自" + (failure ? "修订" : "缺陷") + "方案的同对象、同工况、同判据。" : ""}</p>`;
    if (el("another"))
      el("another").onclick = () => {
        pickObject(view.selected, group[(group.indexOf(picked) + 1) % group.length]);
        el("another").focus({ preventScroll: true });
      };
    if (el("bad"))
      el("bad").onclick = () => {
        const i = nextProblem >= 0 ? nextProblem : firstProblem;
        pickObject(rows[i].target, i);
        el("bad").focus({ preventScroll: true });
      };
    attach(el("details"), "material", (v) => {
      inspector = "bom";
      recs();
      const row = all("[data-part]", recordArea)[Number(v)];
      row.focus();
      row.scrollIntoView({ block: "center" });
    });
    draw();
    recs();
    stop = probe(el("replay"), m, view, mode, draw, (k) => {
      mode = k;
      const idx = rows.findIndex((x) => x.rule === "A-PEAK" && x.case === mode);
      if (idx >= 0) pickObject(rows[idx].target, idx);
      else refresh();
      el("event")?.focus({ preventScroll: true });
    });
    attach(el("replay"), "key-id", (v) => pickObject(v));
  }
  function fallback() {
    const current = stage;
    stage = undefined;
    current?.dispose();
    viewing = false;
    el("views").hidden = true;
    el("tools3d").hidden = true;
    draw();
  }
  const enterNative = async () => {
    if (!stage || !key || failure) return;
    const seq = ++stamp;
    const btn = el<HTMLButtonElement>("native");
    btn.disabled = true;
    try {
      const { files } = await physical("board");
      if (disposed || seq !== stamp) return;
      const size = await stage.importGlb(files["matrix.glb"]);
      if (!size || disposed || seq !== stamp) return;
      viewing = true;
      stop();
      el("visual-key").innerHTML = "<span>KiCad · GLB</span><b>" + showDim(size) + "</b>";
      el("geometry-caption").textContent =
        "原生导出仅含板体和已提供三维模型的元件。选择返回装配后，可按对象查阅力程和间隙。";
      btn.textContent = "返回装配";
      el<HTMLButtonElement>("center").disabled = true;
      root.classList.add("mesh");
    } catch {
      alertUser("无法读取电路板实体，请检查原生导出。");
      exitNative();
    } finally {
      btn.disabled = false;
    }
  };
  function exitNative() {
    if (!stage) return;
    ++stamp;
    viewing = false;
    root.classList.remove("mesh");
    el("native").innerHTML = icon("cube", 15) + "查看 KiCad 实体";
    stage.setBoxes(m.boxes, key);
    draw();
  }
  try {
    stage = new CadScene(el("space"), (k) => pickObject(k), fallback);
    stage.setBoxes(m.boxes, key);
  } catch {
    fallback();
  }
  for (const [button, viewMode] of [
    ["home", "iso"],
    ["top", "top"],
    ["front", "front"],
    ["back", "back"],
  ])
    el(button).onclick = () => stage?.frame(viewMode);
  el("center").onclick = () => stage?.frame("iso", view.selected);
  el("reset").onclick = () => {
    if (viewing) exitNative();
    resetControls();
    view.press = 0;
    refresh();
    stage?.frame("iso");
  };
  for (const [id, field] of [
    ["unfold", "explode"],
    ["sweep", "section"],
  ] as const) {
    const slider = el<HTMLInputElement>(id);
    slider.oninput = () => {
      view[field] = Number(slider.value);
      get("output[for=" + id + "]", root).textContent = slider.value + "%";
      draw();
    };
  }
  for (const [id, field] of [
    ["solo", "isolate"],
    ["clear", "transparent"],
  ] as const) {
    const c = el<HTMLInputElement>(id);
    c.onchange = () => {
      view[field] = c.checked;
      draw();
      if (id === "solo") stage?.frame("iso");
    };
  }
  for (const c of all<HTMLInputElement>("[data-layer]", root)) {
    const k = c.dataset.layer!;
    c.onchange = () => {
      if (c.checked) view.hidden.delete(k);
      else view.hidden.add(k);
      draw();
    };
  }
  if (el("native"))
    el("native").onclick = () => {
      if (viewing) {
        exitNative();
        refresh();
      } else void enterNative();
    };
  el<HTMLSelectElement>("object").onchange = (e) =>
    pickObject((e.target as HTMLSelectElement).value);
  attach(root, "record", (k) => {
    inspector = k;
    recs();
  });
  if (el("exchange"))
    el("exchange").onclick = async () => {
      try {
        const a = await physical(asset);
        download(a.bytes, "TexSys-" + asset + ".zip", "application/zip");
      } catch {
        alertUser("交换文件校验失败，未导出。");
      }
    };
  el("report").onclick = () => {
    const { sheets, ...extract } = m;
    download(
      JSON.stringify(
        { format: "texsys.review.extract/1", ...extract, sheets: Object.keys(sheets) },
        null,
        2,
      ) + "\n",
      m.name + ".json",
      "application/json",
    );
  };
  refresh();
  return () => {
    disposed = true;
    ++stamp;
    stop();
    stage?.dispose();
  };
}
