"use strict";
const $ = (id) => document.getElementById(id);
const data = JSON.parse($("data").textContent);
const { plan, cae, selection, review } = data;
if (data.printed)
  for (const a of document.querySelectorAll("a[data-print]")) {
    a.href = a.dataset.print;
    a.hidden = false;
  }
const entries = Object.entries,
  values = Object.values;
const esc = (x) =>
  String(x)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const num = (x, n = 2) =>
  x.toLocaleString("zh-CN", { maximumFractionDigits: n, signDisplay: "negative" });
const statusText = {
  pass: "模型内通过",
  indeterminate: "待核",
  fail: "越界",
  pending: "待核",
  excluded: "不适用",
};
const status = (x) => `<b class="${x === "pass" ? "good" : "risk"}">${statusText[x]}</b>`;
const link = (url, text) =>
  `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(text)} ↗</a>`;
const table = (head, rows) =>
  `<table><thead><tr>${head.map((x) => "<th>" + x + "</th>").join("")}</tr></thead><tbody>${rows.map((row) => "<tr>" + row.map((x) => "<td>" + x + "</td>").join("") + "</tr>").join("")}</tbody></table>`;
const kpis = (rows) =>
  rows
    .map(([name, value]) => `<div><small>${name}</small><strong>${value}</strong></div>`)
    .join("");
function select(button, on) {
  button.setAttribute("aria-pressed", String(on));
}
function tabs(id, names, fn) {
  names.forEach((name, i) => {
    const b = document.createElement("button");
    b.textContent = name;
    b.onclick = () => {
      for (const child of $(id).children) select(child, child === b);
      fn(i);
    };
    $(id).append(b);
  });
  $(id).firstChild.click();
}
function row(id, html, fn) {
  const b = document.createElement("button");
  b.className = "row";
  b.innerHTML = html;
  b.onclick = () => {
    for (const child of $(id).children) select(child, child === b);
    fn();
  };
  $(id).append(b);
  return b;
}
const clamp = (v, a, b) => Math.max(a, Math.min(v, b));
function slider(id, limit, changed) {
  const el = $(id);
  let current = 0;
  el.setAttribute("aria-valuemin", "0");
  const set = (value) => {
    current = clamp(Math.round(value), 0, limit());
    el.firstElementChild.style.width = (100 * current) / limit() + "%";
    el.setAttribute("aria-valuemax", String(limit()));
    el.setAttribute("aria-valuenow", String(current));
    changed(current);
  };
  const seek = (e) =>
    set(((e.clientX - el.getBoundingClientRect().left) * limit()) / el.clientWidth);
  el.onpointerdown = (e) => {
    el.setPointerCapture(e.pointerId);
    seek(e);
  };
  el.onpointermove = (e) => {
    if (el.hasPointerCapture(e.pointerId)) seek(e);
  };
  el.onkeydown = (e) => {
    const dest = {
      ArrowLeft: current - 1,
      ArrowRight: current + 1,
      ArrowUp: current + 1,
      ArrowDown: current - 1,
      Home: 0,
      End: limit(),
    };
    if (e.key in dest) {
      e.preventDefault();
      set(dest[e.key]);
    }
  };
  return set;
}

const tasks = values(plan.activities);
const it = data.pages.find((p) => p.sheet === "pod-plan").calculations[0][2];
$("snapshot").textContent = "版本 " + data.snapshot.slice(7, 17);
$("metrics").innerHTML = kpis([
  ["IT 负荷", num(it / 1000, 3) + " MW"],
  ["液侧冷量", num(cae.parameters.load_kw) + " kW"],
  [
    "机柜",
    values(selection.assets).filter((x) => x.family === "liquid-cooled-rack").length + " 台",
  ],
  ["方案图纸", Object.keys(data.sheets).length + " 张"],
]);

const layers = {
  rack: ["机柜与舱内设备", "#396580", "#78acc9"],
  plant: ["冷源", "#11968f", "#41cbc2"],
  power: ["供配电", "#d98635", "#f7ad60"],
  supply: ["供水", "#1988ce", "#57beff"],
  return: ["回水", "#cc544b", "#ff7869"],
  fiber: ["弱电", "#8267b3", "#bea2f2"],
  steel: ["钢构", "#546878", "#839eaf"],
  base: ["基础", "#a2adb4", "#6a8290"],
  shell: ["围护", "#c5d2d6", "#adbdc9"],
  roof: ["屋面", "#c8d4da", "#b8c3c9"],
  services: ["附属设施", "#857255", "#d8bb87"],
  site: ["场地", "#dae4e3", "#294154"],
};
let yaw = -0.36,
  pitch = 0.81,
  zoom = 1,
  pan = [0, 0],
  topDown = false,
  day = plan.duration_days;
let dark = false,
  faces = [],
  playing = null,
  drag = null,
  selected = null,
  center = null;
const hidden = new Set(["roof", "shell"]);
const canvas = $("scene"),
  ctx = canvas.getContext("2d");
const renderer = window.createRenderer(data.mesh);
canvas.dataset.mode = renderer ? "usd" : "envelopes";
const palette = (key) => layers[key][dark ? 2 : 1];
const token = (k) =>
  getComputedStyle(document.documentElement)
    .getPropertyValue("--" + k)
    .trim();
function legend() {
  $("legend").innerHTML = entries(layers)
    .filter(([k]) => !hidden.has(k))
    .map(([k, v]) => `<span><i style="background:${palette(k)}"></i>${v[0]}</span>`)
    .join("");
}
function shade(hex, light) {
  const a = [1, 3, 5].map((i) =>
    clamp(Math.round(parseInt(hex.slice(i, i + 2), 16) * light), 0, 255),
  );
  return "rgb(" + a.join(",") + ")";
}
function draw() {
  const w = canvas.clientWidth,
    h = canvas.clientHeight;
  if (!w || !h) return;
  const dpi = Math.min(window.devicePixelRatio || 1, 2);
  if (canvas.width !== Math.round(w * dpi) || canvas.height !== Math.round(h * dpi)) {
    canvas.width = Math.round(w * dpi);
    canvas.height = Math.round(h * dpi);
  }
  ctx.setTransform(dpi, 0, 0, dpi, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const a = topDown ? 0 : yaw,
    b = topDown ? Math.PI / 2 : pitch;
  const c = Math.cos(a),
    s = Math.sin(a),
    d = Math.cos(b),
    f = Math.sin(b);
  const [x0, y0, x1, y1] = plan.boundary_m,
    l = x1 - x0,
    breadth = y1 - y0;
  const scale =
    zoom *
    0.95 *
    Math.min(
      w / (l * Math.abs(c) + breadth * Math.abs(s)),
      h / ((l * Math.abs(s) + breadth * Math.abs(c)) * f + 10 * d),
    );
  function point([x, y, z]) {
    x -= center ? center[0] : (x1 + x0) / 2;
    y -= center ? center[1] : (y1 + y0) / 2;
    return [
      w / 2 + pan[0] + scale * (c * x - s * y),
      h / 2 + pan[1] - scale * ((s * x + c * y) * f + (z - 2) * d),
      -(s * x + c * y) * d + (z - 2) * f,
    ];
  }
  function path(points) {
    ctx.beginPath();
    points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
  }
  ctx.strokeStyle = token("grid");
  ctx.lineWidth = 0.6;
  const corners = [
    [x0, y0, 0],
    [x1, y0, 0],
    [x1, y1, 0],
    [x0, y1, 0],
  ].map(point);
  path(corners);
  ctx.fillStyle = dark ? "#203b4a" : "#f4f8fa";
  ctx.fill();
  ctx.stroke();
  ctx.globalAlpha = 0.5;
  for (let x = x0; x < x1; x += 4) {
    path(
      [
        [x, y0, 0],
        [x, y1, 0],
      ].map(point),
    );
    ctx.stroke();
  }
  for (let y = y0; y < y1; y += 4) {
    path(
      [
        [x0, y, 0],
        [x1, y, 0],
      ].map(point),
    );
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  ctx.fillStyle = token("sub");
  ctx.font = "12px system-ui";
  const north = point([x1 - 5, y1 - 4, 0]);
  ctx.save();
  ctx.translate(north[0], north[1]);
  ctx.rotate(Math.atan2(-s, c * f));
  ctx.fillText("↑ N", 0, 0);
  ctx.restore();
  faces = [];
  let visible;
  if (renderer) {
    visible = renderer.draw({
      ctx,
      w,
      h,
      pan,
      hidden,
      selected,
      day,
      center,
      scale,
      rotation: [c, s, d, f],
      mid: [(x1 + x0) / 2, (y1 + y0) / 2],
      colors: palette,
      dark,
    });
  } else {
    for (const shape of plan.shapes) {
      if (day < shape.day || hidden.has(shape.layer)) continue;
      const [x, y, z] = shape.min,
        [X, Y, Z] = shape.max;
      const v = [
        [x, y, z],
        [X, y, z],
        [X, Y, z],
        [x, Y, z],
        [x, y, Z],
        [X, y, Z],
        [X, Y, Z],
        [x, Y, Z],
      ].map(point);
      function face(indexes, light) {
        const pts = indexes.map((i) => v[i]);
        const depth = pts.reduce((r, p) => r + p[2], 0) / 4;
        faces.push({ shape, pts, depth, color: shade(palette(shape.layer), light) });
      }
      face([4, 5, 6, 7], 1.12);
      if (!topDown) {
        face(c > 0 ? [0, 1, 5, 4] : [2, 3, 7, 6], 0.87);
        face(s < 0 ? [1, 2, 6, 5] : [3, 0, 4, 7], 0.72);
      }
    }
    const order = (face) =>
      face.shape.layer === "base" ? -1 : face.shape.layer === "roof" ? 1 : 0;
    faces.sort((a, b) => order(a) - order(b) || a.depth - b.depth);
    ctx.lineWidth = 0.55;
    for (const { shape, pts, color } of faces) {
      path(pts);
      ctx.fillStyle = shape === selected ? token("hi") : color;
      ctx.fill();
      ctx.strokeStyle = dark ? "#0b233884" : "#17334666";
      ctx.stroke();
    }
    if (selected) {
      ctx.lineWidth = 2;
      ctx.strokeStyle = token("hi");
      for (const face of faces)
        if (face.shape === selected) {
          path(face.pts);
          ctx.stroke();
        }
    }
    visible = plan.shapes.filter((o) => day >= o.day && !hidden.has(o.layer)).length;
  }
  canvas.dataset.visible = String(visible);
  const pixels = scale * 5;
  ctx.lineWidth = 2;
  ctx.strokeStyle = token("sub");
  ctx.fillStyle = token("sub");
  ctx.beginPath();
  ctx.moveTo(w - 20 - pixels, h - 22);
  ctx.lineTo(w - 20, h - 22);
  ctx.stroke();
  ctx.fillText("5 m", w - 20 - pixels, h - 29);
  const item = selected && day >= selected.day && !hidden.has(selected.layer) ? selected : null;
  $("object").textContent = item
    ? `${item.id}\u3000·\u3000第 ${item.day} 天\u3000${item.guid || plan.activities[item.activity].name}`
    : `${topDown ? "总平面" : "轴测图"}\u3000/\u3000${num(visible)} 个可见${renderer ? "图元" : "包络"}`;
}
canvas.onpointerdown = (e) => {
  canvas.setPointerCapture(e.pointerId);
  drag = [e.clientX, e.clientY, yaw, pitch, ...pan];
};
canvas.onpointermove = (e) => {
  if (!drag) return;
  const dx = e.clientX - drag[0],
    dy = e.clientY - drag[1];
  if (e.shiftKey || topDown) pan = [drag[4] + dx, drag[5] + dy];
  else {
    yaw = drag[2] + dx * 0.006;
    pitch = clamp(drag[3] + dy * 0.006, 0.15, 1.55);
  }
  draw();
};
canvas.onpointerup = (e) => {
  if (drag && Math.hypot(e.clientX - drag[0], e.clientY - drag[1]) < 4) {
    const rect = canvas.getBoundingClientRect();
    selected = renderer
      ? renderer.pick((e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height)
      : faces
          .slice()
          .reverse()
          .find(({ pts }) => {
            const p = new Path2D();
            pts.forEach(([x, y], i) => (i ? p.lineTo(x, y) : p.moveTo(x, y)));
            p.closePath();
            return ctx.isPointInPath(
              p,
              ((e.clientX - rect.left) * canvas.width) / rect.width,
              ((e.clientY - rect.top) * canvas.height) / rect.height,
            );
          })?.shape;
  }
  drag = null;
  draw();
};
canvas.onpointercancel = () => {
  drag = null;
};
canvas.onwheel = (e) => {
  e.preventDefault();
  zoom = clamp(zoom * Math.exp(-e.deltaY * 0.001), 0.55, 6);
  draw();
};
canvas.onkeydown = (e) => {
  if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "+", "=", "-"].includes(e.key)) return;
  e.preventDefault();
  yaw += e.key === "ArrowLeft" ? -0.1 : e.key === "ArrowRight" ? 0.1 : 0;
  pitch = clamp(pitch + (e.key === "ArrowUp" ? 0.1 : e.key === "ArrowDown" ? -0.1 : 0), 0.15, 1.55);
  zoom = clamp(zoom * (e.key === "-" ? 0.9 : e.key.length === 1 ? 1.1 : 1), 0.55, 6);
  draw();
};
new ResizeObserver(draw).observe(canvas);
$("camera").onclick = () => {
  topDown = !topDown;
  pan = [0, 0];
  $("camera").textContent = topDown ? "轴测" : "俯视";
  draw();
};
$("fit").onclick = () => {
  yaw = -0.36;
  pitch = 0.81;
  pan = [0, 0];
  zoom = 1;
  selected = null;
  center = null;
  draw();
};
for (const [id, layer] of [
  ["roof", "roof"],
  ["walls", "shell"],
]) {
  $(id).onclick = () => {
    if (hidden.has(layer)) hidden.delete(layer);
    else hidden.add(layer);
    select($(id), !hidden.has(layer));
    legend();
    draw();
  };
}
function pause() {
  clearInterval(playing);
  playing = null;
  $("play").textContent = day === plan.duration_days ? "回放" : "播放";
}
const setDay = slider(
  "day",
  () => plan.duration_days,
  (n) => {
    day = n;
    $("when").textContent = `第 ${n} / ${plan.duration_days} 天`;
    $("count").textContent =
      `${tasks.filter((t) => t.finish <= day).length} / ${tasks.length} 项完成`;
    tasks.forEach((task, i) => {
      const el = $("tasks").children[i];
      el.classList.toggle("complete", task.finish <= day);
      el.classList.toggle("current", task.start <= day && day < task.finish);
      select(el, task.start <= day && day < task.finish);
    });
    if (!playing || day === plan.duration_days) pause();
    draw();
  },
);
for (const t of tasks) {
  const button = row(
    "tasks",
    `<small>${String(t.start + 1).padStart(2, "0")}</small><span>${esc(t.name)}</span><span class="track"><i style="left:${(t.start * 100) / plan.duration_days}%;width:${(100 * t.days) / plan.duration_days}%"></i></span>`,
    () => {
      pause();
      setDay(t.finish);
    },
  );
  button.title = `${t.first_date} 至 ${t.last_date} · ${t.resource} · ${t.float_days ? "总时差 " + t.float_days + " 天" : "关键工序"}`;
}
$("play").onclick = () => {
  if (playing) {
    pause();
    return;
  }
  if (day === plan.duration_days) setDay(0);
  $("play").textContent = "暂停";
  playing = setInterval(() => setDay(day + 1), 260);
};
$("day").addEventListener("pointerdown", pause);
const heavy = values(plan.lifts).sort((a, b) => b.hook_kg - a.hook_kg)[0];
$("lift").textContent =
  `控制吊件 ${heavy.object}\u3000含索具 ${num(heavy.hook_kg / 1000)} t。${heavy.margin_kg < 0 ? "超出假设能力" : "实际吊装能力待核"}。`;
$("planScope").textContent =
  "4D USD 含 " +
  num(plan.installation.primitives) +
  " 个图元。" +
  (renderer ? "当前显示综合模型，" : "当前为包络预览，") +
  "备选场坪另核。";
legend();
setDay(day);

const labels = ["正常切换", "恢复延迟", "机组降额", "叠加工况"];
const ids = ["transfer", "delay", "derating", "combined"];
let currentCase = cae.cases.transfer;
const setSample = slider(
  "second",
  () => currentCase.trace.length - 1,
  (i) => {
    const [t, temp, kw, gen, kwh] = currentCase.trace[i];
    const marker = $("cursor");
    if (marker)
      marker.setAttribute(
        "transform",
        "translate(" + (60 + (692 * i) / (currentCase.trace.length - 1)) + " 0)",
      );
    $("reading").textContent =
      `${num(t)} s\u3000·\u3000${num(temp)} °C\u3000·\u3000制冷 ${num(kw)} kW\u3000·\u3000发电侧需求 ${num(gen)} kW\u3000·\u3000电池 ${num(kwh)} kWh`;
  },
);
function plot(index) {
  currentCase = cae.cases[ids[index]];
  const r = currentCase,
    p = cae.parameters;
  $("values").innerHTML = kpis([
    ["失电时长", r.blackout_s + " s"],
    ["现场降额", num(r.derate * 100, 3) + " %"],
    ["混合峰温", num(r.peak_c) + " °C"],
    ["出力余量", num(r.power_margin_kw) + " kW"],
  ]);
  const maxTemp = Math.ceil(Math.max(p.limit_c, ...values(cae.cases).map((x) => x.peak_c))) + 1;
  const minTemp = Math.floor(p.setpoint_c) - 1,
    upper = Math.ceil(p.installed_cooling_kw / 500) * 500;
  const maxTime = cae.settings.duration_s;
  const x = (t) => 60 + (692 * t) / maxTime,
    y = (v) => 169 - (134 * (v - minTemp)) / (maxTemp - minTemp),
    power = (k) => 279 - (66 * k) / upper;
  const points = (col, fn) => r.trace.map((q) => x(q[0]) + "," + fn(q[col])).join(" ");
  let svg = "";
  for (let i = 0; i <= 5; i++) {
    let a = x((maxTime * i) / 5);
    svg += `<path stroke="var(--line)" d="M${a} 29V285"/><text text-anchor="middle" x="${a}" y="310">${num((maxTime * i) / 5)} s</text>`;
  }
  for (let v of [minTemp, maxTemp, p.limit_c]) {
    const hue = v === p.limit_c ? "var(--hi)" : "var(--line)";
    svg += `<path d="M60 ${y(v)}H752" stroke="${hue}" stroke-dasharray="4 3"/><text x="5" y="${y(v) + 4}">${num(v)}°</text>`;
  }
  $("graph").innerHTML =
    svg +
    `<text x="60" y="16">混合水温 / °C</text><text x="580" y="16">温度限值 ${num(p.limit_c)} °C</text>
    <polyline fill="none" stroke="var(--chart)" stroke-width="3" points="${points(1, y)}"/>
    <text x="60" y="199">实际供冷 / kW</text><text x="4" y="225">${upper}</text><text x="20" y="281">0</text>
    <path fill="none" stroke="var(--line)" d="M60 279H752M60 213H752"/>
    <polyline fill="none" stroke="var(--accent)" stroke-width="3" points="${points(2, power)}"/>
    <path id="cursor" stroke="var(--text)" d="M0 24V286" stroke-dasharray="3 2"/>`;
  setSample(Math.round(r.peak_s / cae.settings.sample_s));
  const details = [
    ["混合峰温时刻", num(r.peak_s) + " s"],
    ["首次超温", r.first_hot_s === null ? "窗口内未发生" : num(r.first_hot_s) + " s"],
    ["恢复设定温度", r.recovered_s === null ? "窗口内未恢复" : num(r.recovered_s) + " s"],
    ["电池时间余量", num(r.battery_margin_s) + " s"],
    ["供冷能力上限", num(r.cooling_ceiling_kw) + " kW"],
    ["热容需求 / 现有", num(r.required_storage_factor, 3) + " 倍"],
    [
      "水温约束下的失电时限",
      r.blackout_limit_s === null ? "供冷不足" : num(r.blackout_limit_s) + " s",
    ],
    ["峰温误差", num(r.error_k, 6) + " K"],
    ["热平衡残差", num(r.energy_residual_kj, 7) + " kJ"],
  ];
  const sized = r.sizing,
    lower = sized.governing === "cooling" ? "冷源受限" : "无可用机组";
  const bound = (v) => (v === null ? lower : num(v, 2) + " kW");
  const sizing = [
    ["有效水量下限", num(sized.min_effective_m3, 3) + " m³"],
    ["在线名义水量", num(p.flowing_volume_m3, 3) + " m³"],
    ["名义水量缺口", num(sized.added_nominal_m3, 3) + " m³"],
    ["供冷能力下限", bound(sized.required_cooling_kw)],
    ["机组毛功率下限", bound(sized.min_gross_kw)],
    ["额定毛功率缺口", bound(sized.added_gross_kw)],
  ];
  const pairs = (rows) =>
    "<dl>" + rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("") + "</dl>";
  $("caseNotes").innerHTML =
    status(r.status) +
    pairs(details) +
    (r.violations.length
      ? r.violations
          .map((code) => `<p>${esc(review.practice.find((row) => row.id === code).hazard)}</p>`)
          .join("")
      : "<p>模型结论仅限本次工况与假设条件。</p>") +
    "<h3>按 " +
    num(sized.recovery_by_s) +
    " s 内恢复反算</h3>" +
    pairs(sizing) +
    "<p>水量下限假设恢复后有足够冷量。固定升载斜率、有效率、辅机功率与 COP。仅用于定位瓶颈，未核变配电和设备选型。" +
    link("sizing.csv", "下限表") +
    "</p>" +
    "<p>" +
    esc(cae.settings.assumed_flow_basis) +
    "</p>";
  $("caseNotes").scrollTop = 0;
}
tabs("cases", labels, plot);
$("caeScope").textContent = cae.limits;
function drawing(key) {
  const page = data.sheets[key];
  $("drawingName").textContent = page.drawing_number + "\u3000" + page.title;
  $("drawing").src = page.file;
  $("full").href = page.file;
  for (const child of $("sheets").children) select(child, child.dataset.key === key);
}
for (const [key, page] of entries(data.sheets)) {
  const button = row(
    "sheets",
    `<small>${esc(page.drawing_number.replace("AIDC-", ""))}</small><span>${esc(page.title)}</span>`,
    () => drawing(key),
  );
  button.dataset.key = key;
}
$("total").textContent = values(data.sheets).length + " 张";
$("find").oninput = (e) => {
  const word = e.target.value.trim().toLowerCase();
  let count = 0;
  for (const child of $("sheets").children) {
    const p = data.sheets[child.dataset.key];
    const show = (p.title + " " + p.drawing_number).toLowerCase().includes(word);
    child.style.display = show ? "flex" : "none";
    if (show) count++;
  }
  $("total").textContent = count ? count + " 张" : "无匹配图纸";
};
drawing("coordination");
const cadNames = {
  "cad-site": "总图",
  "cad-architecture-l01": "建筑",
  "cad-generator-yard": "发电场坪",
  "cad-structure-l01": "结构",
  "cad-structure-footings": "基础",
  "cad-facilities-water": "设施水",
};
$("cad").innerHTML =
  "<span>CAD 图纸\u3000/\u3000DXF</span>" +
  entries(data.cad)
    .map(([k, v]) => `<a download href="${esc(v)}">${esc(cadNames[k] || k)} ↓</a>`)
    .join("");
data.pages.forEach((p, i) => {
  row(
    "contents",
    `<small>${String(i + 1).padStart(2, "0")}</small><span>${esc(p.title)}</span>`,
    () => {
      $("bookTitle").textContent = p.discipline + "\u3000/\u3000" + p.title;
      $("chapter").innerHTML =
        table(
          ["校核量", "依据", "计算值", "单位"],
          p.calculations.map(([k, v, n, u]) => [esc(k), esc(v), num(n, 5), esc(u)]),
        ) +
        `<p>${esc(p.boundary)}</p><h3>责任人复核事项</h3>${p.pending.map((x) => "<p>" + esc(x) + "</p>").join("")}
      <h3>图纸与计算记录</h3><p>${link(data.sheets[p.sheet].file, data.sheets[p.sheet].title)}\u3000${p.references.map((k) => link(data.files[k], k)).join("\u3000")}</p>`;
      $("chapter").scrollTop = 0;
    },
  );
});
$("contents").firstChild.click();

const itemMap = new Map(selection.items.map((item) => [item.id, item]));
function references(doc) {
  const labels = {
    entry: "SDL",
    specification: "规格",
    geometry: "USD",
    symbol: "符号",
    behavior: "行为",
    manifest: "清单",
    liberty: "性能",
  };
  return entries(doc.exports)
    .map(([k, path]) => link(path, labels[k] || k))
    .join("\u3000");
}
function showAsset(name) {
  const shape = plan.shapes.find((s) => s.guid === selection.assets[name].guid);
  if (!shape) return;
  document.querySelector('[data-page="build"]').click();
  if (!hidden.has("roof")) $("roof").click();
  if (hidden.has(shape.layer)) $("walls").click();
  if (!topDown) $("camera").click();
  selected = shape;
  center = shape.min.map((v, i) => (v + shape.max[i]) / 2);
  pan = [0, 0];
  zoom = 4;
  setDay(shape.day);
  canvas.focus({ preventScroll: true });
}
function assetRegister(target) {
  const wrap = document.createElement("div");
  wrap.className = "register";
  wrap.innerHTML =
    '<div class="lookup"><input id="assetSearch" type="search" placeholder="查找设备、子件、端口或 GUID" aria-label="查找装配实例"><div id="assetRows" class="scroll"></div></div><div class="scroll padded" id="assetDetail"></div>';
  target.append(wrap);
  function open(name) {
    const a = selection.assets[name],
      host = a.frame === "site" ? "场地" : "方舱";
    const parts = a.items.map((id) => itemMap.get(id));
    const ports = entries(a.ports_m).map(([key, p]) => [esc(key), ...p.map((v) => num(v, 4))]);
    const bound = entries(a.parameters).filter(([, v]) => v && Object.hasOwn(v, "value"));
    const spec = selection.modules[a.module],
      fit = selection.compatibility.find((c) => c.assembly === a.module);
    const move = selection.replacement[name];
    $("assetDetail").innerHTML =
      `<div class="assetHead"><h2>${esc(name)}</h2>` +
      (a.day === null
        ? "<small>施工视图未单列</small>"
        : `<button id="locate">定位至第 ${a.day} 天</button>`) +
      "</div>" +
      `<p>${esc(a.family)}\u3000·\u3000${esc(a.ifc_class)}\u3000·\u3000${esc(a.guid)}</p>
      <p>${host}坐标包络\u3000${a.size_mm.map((v) => num(v, 3)).join(" × ")} mm\u3000·\u3000${esc(plan.activities[a.activity].name)}</p>
      <p>${esc(a.module || "由方舱装配定义")}\u3000${link(data.files["ifc-map"], "IFC 来源")}</p>` +
      (spec ? "<p>" + references(spec) + "</p>" : "") +
      (fit
        ? `<p><b class="risk">基准族直接套用\u3000${statusText[fit.direct_fit]}</b>\u3000X、Y、Z 包络余量分别为 ${fit.margin_mm.join(" / ")} mm。负值表示项目包络不足。</p>`
        : "") +
      (move
        ? "<h3>整机直立更换\u3000" +
          status(move.upright) +
          "</h3>" +
          table(
            ["舱门", "净宽余量，mm", "净高余量，mm"],
            entries(move.doors).map(([id, v]) => [esc(id), v.width_margin_mm, v.height_margin_mm]),
          ) +
          "<p>窄边朝前，未计小车与转弯。" +
          link("replacement.csv", "全场门洞复核") +
          "</p>"
        : "") +
      (bound.length
        ? "<h3>装配参数</h3>" +
          table(
            ["参数", "安装取值", "依据"],
            bound.map(([k, v]) => [
              esc(k),
              esc(v.value) + " " + esc(v.unit || ""),
              esc(v.source || v.state || "待核"),
            ]),
          )
        : "") +
      (ports.length
        ? `<h3>接口位置\u3000/\u3000${host}坐标，m</h3>` + table(["接口", "X", "Y", "Z"], ports)
        : "") +
      "<h3>对应清单</h3>" +
      (parts.length
        ? table(
            ["实例", "族与工作分解", "参数及依据"],
            parts.map((item) => [
              esc(item.id),
              esc(item.family) + "<br>" + esc(item.wbs),
              entries(item.specifications)
                .map(
                  ([k, s]) =>
                    esc(k) +
                    "\u3000" +
                    esc(s.value) +
                    " " +
                    esc(s.unit || "") +
                    "<br><small>" +
                    esc(s.status) +
                    " · " +
                    esc(s.basis) +
                    "</small>",
                )
                .join("<br>") || "无独立名牌参数",
            ]),
          )
        : "<p>子件归入各自的装配实例，未在此重复计数。</p>") +
      "<p>子件按最近的 IFC 父装配归集。父装配的几何、时间与标识仅用于定位。" +
      link("equipment.csv", "全部明细") +
      "</p>";
    if ($("locate")) $("locate").onclick = () => showAsset(name);
    $("assetDetail").scrollTop = 0;
  }
  const list = entries(selection.assets).sort(
    ([a, x], [b, y]) =>
      Number(y.family === "liquid-cooled-rack") - Number(x.family === "liquid-cooled-rack") ||
      a.localeCompare(b),
  );
  for (const [name, a] of list) {
    const b = row("assetRows", `<span>${esc(name)}</span><small>${a.items.length} 项</small>`, () =>
      open(name),
    );
    b.dataset.search = [
      name,
      a.family,
      a.guid,
      ...Object.keys(a.ports_m),
      ...a.items,
      ...a.items.map((id) => itemMap.get(id).family),
    ]
      .join(" ")
      .toLowerCase();
  }
  $("assetSearch").oninput = (e) => {
    const query = e.target.value.toLowerCase().trim();
    let first;
    for (const child of $("assetRows").children) {
      const show = child.dataset.search.includes(query);
      child.style.display = show ? "flex" : "none";
      if (show && !first) first = child;
    }
    $("assetRows").scrollTop = 0;
    if (first) first.click();
    else $("assetDetail").textContent = "未找到匹配的装配实例。";
  };
  $("assetRows").firstChild.click();
}
tabs(
  "catalogTabs",
  ["清单族", "候选型号", "换型复核", "管材与锚固", "阀门", "装配实例", "锁定族库", "快接"],
  (i) => {
    const s = selection;
    $("csv").href =
      [
        "equipment",
        "catalog",
        "substitutions",
        "materials",
        "valves",
        "assets",
        "families",
        "couplings",
      ][i] + ".csv";
    $("parts").classList.toggle("hasRegister", i === 5);
    if (i === 5) {
      $("parts").replaceChildren();
      assetRegister($("parts"));
      return;
    }
    let html = "<p>" + esc(s.scope) + "</p>";
    if (i === 0)
      html +=
        "<p>按最末级子件汇总。查询整柜、机组外形与接口请打开装配实例。</p>" +
        table(
          ["清单族", "数量", "模型", "实例示例"],
          s.families.map((r) => [
            esc(r.family),
            r.quantity + esc(r.unit),
            esc(r.selection.model),
            esc(r.instances.slice(0, 2).join("\u3000")),
          ]),
        );
    if (i === 1)
      html += table(
        ["型号", "类型", "参数与单位", "适用条件", "来源"],
        entries(s.parts).map(([m, [src, k, spec, note]]) => [
          esc(m),
          esc(k),
          entries(spec)
            .map(
              ([key, v]) =>
                esc(key) +
                "\u3000" +
                (key === "annual_h_cap" && v === null ? "本定额不限年时长" : esc(v)),
            )
            .join("<br>"),
          esc(note),
          link(s.sources[src][1], s.sources[src][0]),
        ]),
      );
    if (i === 2) {
      const worst = new Map();
      for (const item of s.substitutions) {
        const key = item.model + item.unit;
        if (!worst.has(key) || worst.get(key).margin > item.margin) worst.set(key, item);
      }
      html += table(
        ["型号", "筛选依据", "控制对象", "最小余量", "结论"],
        [...worst.values()].map((r) => [
          esc(r.model),
          esc(r.criterion),
          esc(r.target),
          num(r.margin, 3) + " " + esc(r.unit),
          status(r.status),
        ]),
      );
    }
    if (i === 3)
      html +=
        `<p>${esc(s.assumption)}</p>` +
        table(
          ["外径 × 壁厚 + 保温", "中心线 / m", "管壁 / kg", "存水 / kg", "保温 / m³"],
          entries(s.pipes).map(([k, r]) => [
            esc(k),
            num(r.length_m),
            num(r.steel_kg),
            num(r.water_kg),
            num(r.insulation_m3, 3),
          ]),
        ) +
        `<p>管壁材料 ${esc(s.material)}\u3000·\u3000设备基础 ${num(s.foundation_concrete_m3)} m³\u3000·\u3000锚栓 ${entries(
          s.anchors,
        )
          .map(([k, v]) => esc(k) + " × " + v)
          .join("\u3000")}</p>`;
    if (i === 4)
      html +=
        `<p>${esc(s.assumption)}</p>` +
        table(
          ["阀位", "型号", "管段", "流量 m³/h", "原压损 kPa", "候选 kPa", "增量 kPa"],
          entries(s.valves).map(([id, v]) => [
            esc(id),
            esc(v.model),
            esc(v.segment),
            num(v.flow_m3_h),
            num(v.base_kpa, 4),
            num(v.candidate_kpa, 4),
            num(v.delta_kpa, 4),
          ]),
        );
    if (i === 6) {
      html +=
        "<h3>引用件与项目包络</h3><p>按同朝向计算各轴余量。负值表示该参考件不能照搬，项目级计算和实物选型需分别核对。</p>" +
        table(
          ["项目族", "引用基准族", "数量", "X / Y / Z 余量，mm", "直接套用"],
          s.compatibility.map((c) => [
            esc(s.modules[c.assembly].name),
            esc(s.modules[c.base].name),
            c.instances.length,
            c.margin_mm.join(" / "),
            status(c.direct_fit),
          ]),
        ) +
        "<h3>项目锁定模块</h3><p>数量含父装配与子件，不可合计作为采购总数。单体文件与整站图纸分别查阅。</p>" +
        table(
          ["族及版本", "装配数", "端口", "包络尺寸，m", "数据依据", "模块文件"],
          values(s.modules).map((m) => [
            esc(m.name) + "<br><small>" + esc(m.version) + "</small>",
            m.count,
            m.port_count,
            m.size_m ? esc(m.size_m.join(" × ")) : "见规格",
            esc(m.basis),
            references(m),
          ]),
        );
    }
    if (i === 7) {
      const control = new Map();
      for (const trial of s.coupling_study) {
        const name = trial.family + "/" + trial.branch_count;
        if (!control.has(name) || control.get(name).delta_kpa < trial.delta_kpa)
          control.set(name, trial);
      }
      html +=
        "<p>" +
        esc(s.coupling_basis) +
        "</p><p>每组列出压损增量最大的机柜，全部逐柜结果见 CSV。</p>" +
        table(
          [
            "系列",
            "并联路数",
            "机柜",
            "单支 L/min",
            "原值 kPa",
            "供回合计 kPa",
            "增量 kPa",
            "系数依据",
          ],
          [...control.values()].map((t) => [
            esc(t.family),
            t.branch_count + " / " + t.max_connections,
            esc(t.rack),
            num(t.flow_l_min_per_branch, 3),
            num(t.reference_pair_kpa, 4),
            num(t.candidate_pair_kpa, 4),
            num(t.delta_kpa, 4),
            esc(t.coefficient_basis),
          ]),
        );
    }
    $("parts").innerHTML = html;
    $("parts").scrollTop = 0;
  },
);
tabs("reviewTabs", ["失效模式", "条文校核", "标准目录", "方案比选"], (i) => {
  let html = "<p>" + esc(review.scope) + "</p>";
  if (i === 0)
    html +=
      "<p>发现项包含压力工况与替换候选。基线判定独立列示，公开事件仅作类比。" +
      link("practice.csv", "规则表") +
      "</p>" +
      table(
        ["规则", "失效模式", "出处", "发现项", "基线", "复核动作"],
        review.practice.map((r) => [
          esc(r.id),
          esc(r.hazard),
          r.origin === "project"
            ? "项目推演"
            : link(review.events[r.origin][1], review.events[r.origin][0]),
          esc(
            r.findings.slice(0, 3).join(" · ") +
              (r.findings.length > 3 ? " 等 " + r.findings.length + " 项" : "") || "未检出",
          ),
          status(r.base_status),
          esc(r.review_action),
        ]),
      );
  if (i === 1)
    html +=
      "<p>GB 50174-2017\u3000·\u3000项目假设下的局部计算，条文适用性和完整性待核。</p>" +
      table(
        ["条号", "检查项", "计算记录", "项目判定", "条款定位"],
        review.clauses.map((r) => [
          esc(r.clause),
          esc(r.title),
          esc(r.message),
          status(r.status),
          esc(r.locator),
        ]),
      );
  if (i === 2)
    html +=
      table(
        ["编号", "标准", "复核范围", "覆盖"],
        review.standards.map((s) => [
          link(s.url, s.number),
          esc(s.name),
          esc(s.review_subject),
          s.coverage === "partial" ? "局部计算" : "索引",
        ]),
      ) + review.watch.map(([k, n, u]) => "<p>" + link(u, k) + "\u3000" + esc(n) + "</p>").join("");
  if (i === 3) {
    const { trials, scope } = cae.options;
    const ref = trials[0];
    html =
      "<p>全场关键负荷不减，失电 " +
      num(ref.blackout_s) +
      " s，现场降额 " +
      num(100 * ref.derate) +
      "%。" +
      "同一冷源、升载和电池条件下比较。" +
      link("alternatives.csv", "下载比选表") +
      "</p>" +
      table(
        ["试算", "定额", "净有功余量 kW", "混合峰温 °C", "恢复时刻 s", "筛查结果", "限制条件"],
        trials.map((t) => [
          esc(t.title),
          link(selection.sources[selection.parts[t.model][0]][1], t.rating),
          num(t.power_margin_kw),
          num(t.peak_c),
          t.recovered_s === null ? "未恢复" : num(t.recovered_s),
          status(t.status),
          esc(t.blockers.join("、") || "需重新设计与复核"),
        ]),
      ) +
      "<h3>单列机位与储油需求</h3><p>每列分别按全场负荷计算。定额按恒定设计负荷含散热器对比，油量按运行机组额定油耗 × " +
      num(ref.required_h) +
      " h。水量按全场统计。</p>" +
      table(
        [
          "试算",
          "运行 / 总台数",
          "负载率 / 上限",
          "新增水量 m³",
          "需油 L",
          "新增净油量 L",
          "油量余量 L",
          "增池 m³",
          "收容余量上限 m³",
        ],
        trials.map((t) => [
          esc(t.title),
          t.running_per_train + " / " + t.positions_per_train,
          num(100 * t.steady_fraction, 3) + "% / " + num(100 * t.max_average_fraction) + "%",
          num(t.extra_nominal_m3, 3),
          num(t.required_fuel_l),
          num(t.added_usable_l),
          num(t.fuel_margin_l),
          num(t.added_containment_m3),
          num(t.upper_containment_margin_m3, 3),
        ]),
      ) +
      "<p>F-010\u3000收容余量已扣项目最低保留量。新增管线存液、罐底余油与扩建场地的新增雨水尚未计入，实际余量可能更低。</p>" +
      "<p>" +
      esc(scope) +
      "</p>";
  }
  $("rules").innerHTML = html;
  $("rules").scrollTop = 0;
});
for (const b of document.querySelectorAll("[data-page]")) {
  b.onclick = () => {
    pause();
    for (const el of document.querySelectorAll(".view")) el.hidden = el.id !== b.dataset.page;
    for (const item of document.querySelectorAll("[data-page]")) select(item, item === b);
    window.scrollTo(0, 0);
    if (b.dataset.page === "build") draw();
  };
}
document.querySelector("[data-page]").click();
$("theme").onclick = () => {
  dark = !dark;
  document.documentElement.classList.toggle("dark", dark);
  legend();
  draw();
};
