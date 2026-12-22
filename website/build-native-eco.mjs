#!/usr/bin/env bun
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { diagram, labels, screen, stages } from "./lib/eco-figure.mjs";

const root = fileURLToPath(new URL("..", import.meta.url));
const inputPath = path.join(root, "build/native-eco/cases.json");
const cssPath = path.join(root, "website/lib/eco-screen.css");
const figurePath = path.join(root, "website/lib/eco-figure.mjs");
const outDir = path.join(root, "website/public/experiments/native-eco");

const EXPECTED_IDS = ["baseline", "upgrade", "partial", "repaired", "missing"];
const CASE_FIELDS = [
  "id",
  "verdict",
  "violations",
  "unresolved",
  "changes",
  "inventory",
  "reference_checks",
  "racks",
  "reference_rack",
  "rack_kw",
  "branch_count",
  "branch_flow_lpm",
  "max_branch_flow_lpm",
  "heat_deficit_kw",
  "residual_kw",
  "required_total_flow_lpm",
  "pod_kw",
  "header_diameter_mm",
  "header_flow_lpm",
  "header_dp_kpa",
  "feeder_r_ohm",
  "ampacity_a",
  "current_a",
  "vdrop_pct",
  "max_vdrop_pct",
  "input_digest",
  "derivation_digest",
  "expected",
  "checks",
  "matches_expected",
];

function assertNoLocalPaths(text, label) {
  if (/\/Users\/|\/private\/|[A-Z]:\\Users\\|texsys-native-eco-/.test(text)) {
    throw new Error(`${label} 包含本机临时或绝对路径，拒绝发布。`);
  }
}

function esc(s = "") {
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function pickPublicData(raw) {
  assertNoLocalPaths(JSON.stringify(raw), "build/native-eco/cases.json");
  if (
    raw.kind !== "texsys-native-eco" ||
    raw.matches_expected !== true ||
    raw.distinct_derivations !== true
  ) {
    throw new Error("build/native-eco/cases.json 未通过完整预期或重算校验。");
  }
  const actualIds = (raw.cases || []).map((c) => c.id);
  if (JSON.stringify(actualIds) !== JSON.stringify(EXPECTED_IDS)) {
    throw new Error(`期望 5 个状态 ${EXPECTED_IDS.join(", ")}，实际为 ${actualIds.join(", ")}`);
  }
  const cases = raw.cases.map((c) => {
    const out = {};
    for (const key of CASE_FIELDS) {
      if (!(key in c)) throw new Error(`状态 ${c.id} 缺少字段 ${key}`);
      out[key] = c[key];
    }
    return out;
  });
  return {
    kind: raw.kind,
    schema_version: raw.schema_version,
    task: raw.task,
    mode: raw.mode,
    baseline_source: raw.baseline_source,
    upgrade_source: raw.upgrade_source,
    provenance: raw.provenance,
    distinct_derivations: raw.distinct_derivations,
    coverage: raw.coverage,
    matches_expected: raw.matches_expected,
    cases,
  };
}

function footSummary(c) {
  const base =
    c.verdict === "pass"
      ? `已查规则全部通过（0 项违例，0 项未决）。`
      : c.verdict === "fail"
        ? `检出 ${c.violations.length} 项硬门禁违例：${c.violations.map((v) => `${v.rule}（${v.target}）`).join("、")}。`
        : `返回无法判定（${c.unresolved.length} 项未决）：${c.unresolved.map((u) => `${u.reason}（${u.target}）`).join("、")}。`;
  const ampNote = c.reference_checks?.ampacity_exceeded
    ? ` 独立解析校核另见 DC-BUS-1 计算电流 ${c.current_a.toFixed(1)} A 超过输入额定载流量 ${c.ampacity_a.toFixed(0)} A（T04 full 未将该项列入硬门禁）。`
    : ` 独立解析校核确认计算电流 ${c.current_a.toFixed(1)} A 未超过额定载流量 ${c.ampacity_a.toFixed(0)} A。`;
  return `${esc(base)}<strong>边界：</strong>${esc(ampNote.trim())}`;
}

function renderRecordHtml(data) {
  const rows = data.cases
    .map((c) => {
      const changes = c.changes.length
        ? c.changes
            .map(
              (ch) =>
                `<code>${esc(ch.target)}.${esc(ch.field)}: ${esc(ch.before)} → ${esc(ch.after)}</code>`,
            )
            .join("<br>")
        : "—（基准输入）";
      const viols = c.violations.length
        ? c.violations
            .map((v) => `<code>${esc(v.rule)}</code> @ <code>${esc(v.target)}</code>`)
            .join("<br>")
        : "无";
      const unres = c.unresolved.length
        ? c.unresolved
            .map((u) => `<code>${esc(u.reason)}</code> @ <code>${esc(u.target)}</code>`)
            .join("<br>")
        : "无";
      const ampTag = c.reference_checks.ampacity_exceeded ? "超载（未入硬门禁）" : "未超载";
      return `<div style="margin:12px 0;padding:12px 0;border-top:1px solid var(--line)">
        <p><strong>${esc(c.id)}</strong> · 判定 <code>${esc(c.verdict)}</code> · 馈线电流校核 <code>${ampTag}</code></p>
        <p>输入摘要：<code>${esc(c.input_digest)}</code><br>派生摘要：<code>${esc(c.derivation_digest)}</code></p>
        <p>相对上一阶段变更：${changes}</p>
        <p>硬门禁违例（${c.violations.length}）：${viols}</p>
        <p>未决阻断（${c.unresolved.length}）：${unres}</p>
      </div>`;
    })
    .join("");
  const locks = Object.entries(data.provenance.locked_packages)
    .map(([k, v]) => `<code>${esc(k)}=${esc(v.slice(0, 19))}…</code>`)
    .join(" · ");
  return `<p><strong>任务来源：</strong><code>${esc(data.task)}</code>（模式 <code>${esc(data.mode)}</code>）· 覆盖统计：预期违例 ${data.coverage.expected_violations} 项，漏检 ${data.coverage.missed_violations} 项，意外违例 ${data.coverage.unexpected_violations} 项，未决算例 ${data.coverage.unresolved_cases} 份（${data.coverage.unresolved_items} 项），现场漏报率：未知（<code>null</code>）。</p>
    <p><strong>基线源：</strong><code>${esc(data.baseline_source)}</code>（<code>${esc(data.provenance.baseline_file_digest)}</code>）<br>
    <strong>扩容源：</strong><code>${esc(data.upgrade_source)}</code>（<code>${esc(data.provenance.upgrade_file_digest)}</code>）<br>
    <strong>裁判摘要：</strong><code>${esc(data.provenance.judge_engine_digest)}</code> · <strong>PDK 锁：</strong><code>${esc(data.provenance.pdk_lock)}</code>（<code>${esc(data.provenance.pdk_lock_digest)}</code>）</p>
    <p><strong>锁定工程闭包（${Object.keys(data.provenance.locked_packages).length} 包）：</strong>${locks}</p>
    <p><strong>本地复跑命令：</strong><code>uv run --locked tools/run_native_eco.py --output build/native-eco/cases.json</code></p>
    ${rows}`;
}

function buildHtml(data, css, figureSrc) {
  const initialStage = stages[0];
  const initialCase = data.cases[0];
  const initialScreen = screen(initialCase);
  const inlineFigure = figureSrc.replace(/^export\s+/gm, "");
  const jsonText = JSON.stringify(data).replaceAll("<", "\\u003c");
  const navButtons = stages
    .map(
      ([id, name], idx) =>
        `<button type="button" data-stage="${esc(id)}" aria-pressed="${idx === 0 ? "true" : "false"}"><b class="caps">0${idx + 1}</b><span>${esc(name)}</span></button>`,
    )
    .join("");
  const initialDl = initialScreen
    .map(
      ([label, val, unit, sub, bad]) =>
        `<div><dt>${esc(label)}<small>${esc(sub)}</small></dt><dd class="${bad == null ? "indeterminate" : bad ? "fail" : ""}">${esc(val)} <span>${esc(unit)}</span></dd></div>`,
    )
    .join("");

  const extraCss = `
.film-section{margin:16px 0;background:var(--paper);border:1px solid var(--line);border-radius:8px;padding:18px 20px}
.film-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.film-head h2{margin:0;font-size:18px}
.film-section video{display:block;width:100%;max-height:540px;background:#0d2237;border-radius:6px;border:1px solid var(--line)}
.film-links{display:flex;gap:14px;flex-wrap:wrap;margin-top:12px;font-size:14px}
.film-links a{color:var(--blue);text-decoration:none}
.film-links a:hover{text-decoration:underline}
footer a{color:var(--blue);text-decoration:none}
footer a:hover{text-decoration:underline}
`;

  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0d2237">
<title>AIDC 原生扩容实算回放（135 → 180 kW）— TexSys</title>
<meta name="description" content="T04 五状态原生工程变更实算回放：135 kW 基线、180 kW 扩容五项违规、仅增支路压降超限、联合修复通过与缺型号无法判定。">
<style>
${css}
${extraCss}
</style>
</head>
<body>
<main>
  <header>
    <div class="brand">
      <svg width="24" height="24" viewBox="0 0 28 28" aria-hidden="true"><path d="M2 24V4h6l6 11 6-11h6v20h-6V14l-6 11-6-11v10Z" fill="currentColor"/></svg>
      <span>TexSys</span>
      <span class="kicker">T04 原生工程变更实算回放</span>
    </div>
    <div class="controls">
      <button type="button" id="toggle-play" aria-pressed="false">自动播放</button>
      <button type="button" id="toggle-theme" aria-pressed="false">深色视图</button>
    </div>
  </header>

  <h1>单柜升至 <strong>180 kW</strong>，跨专业约束怎样传导？</h1>
  <p class="intro">五份原生设计由同一锁定裁判复算（T04 full 模式 · 2 机柜 Pod 算例）。可切换阶段查看几何、液冷与母线压降，或展开完整摘要与影片。</p>

  <nav aria-label="设计阶段切换">${navButtons}</nav>

  <section class="board" aria-labelledby="stage-title">
    <div class="grid">
      <figure>
        <div class="legend">
          <span class="caps">CO-SIM / FRC · TRC · EEO</span>
          <span>正常：蓝/金 · 超限：红 · 未知：琥珀</span>
        </div>
        <div id="stage-svg">${diagram(initialCase, 0)}</div>
        <figcaption>
          <span id="stage-cap-left">${esc(initialCase.inventory.rack_model)} × ${initialCase.inventory.rack_count} · ${esc(initialCase.inventory.cdu_model)}</span>
          <span id="stage-cap-right">HDR-N 压损 ${initialCase.header_dp_kpa.toFixed(2)} kPa · ${esc(initialCase.input_digest.slice(0, 17))}</span>
        </figcaption>
      </figure>
      <aside>
        <div id="stage-status" class="status ${esc(initialCase.verdict)}">${esc(labels[initialCase.verdict])}</div>
        <h2 id="stage-title">${esc(initialStage[2])}</h2>
        <p id="stage-note">${esc(initialStage[3])}</p>
        <dl id="stage-metrics">${initialDl}</dl>
      </aside>
    </div>
    <div class="foot" id="stage-foot">${footSummary(initialCase)}</div>
  </section>

  <section class="film-section" aria-labelledby="film-heading">
    <div class="film-head">
      <h2 id="film-heading">五阶段连续演进影片（实算绘图渲染）</h2>
      <small>1280×720 · H.264 · 与上方交互板共用同一份 cases.json 与矢量图逻辑</small>
    </div>
    <video controls preload="metadata" poster="./poster.png">
      <source src="./native-eco.mp4" type="video/mp4">
      当前浏览器不支持内嵌 MP4 播放，可点击下方链接下载观看。
    </video>
    <div class="film-links">
      <a href="./native-eco.mp4" download>下载演示影片（MP4）</a>
      <a href="./cases.json" download>下载实算数据（cases.json）</a>
      <a href="/texsys/">查看 TexSys 产品页</a>
      <a href="/docs/quick-start/">本地重跑指南</a>
    </div>
  </section>

  <details>
    <summary>展开五阶段输入修订、变更列表、违例对象与独立校核证据</summary>
    <div id="record">${renderRecordHtml(data)}</div>
  </details>

  <footer>
    <p>研究案例边界：展示数据全部来自 <code>tools/run_native_eco.py</code> 对 T04 隔离副本的实算结果，其中参考物性与快接头流限（9.0 L/min）为基准模型假设，不替代现场实测校准或正式工程签核。</p>
    <div class="row">
      <a href="/">Movement 首页</a>
      <a href="/texsys/">TexSys</a>
      <a href="/lab/pipe-change/">历史设施水实验</a>
    </div>
  </footer>
</main>

<script type="application/json" id="eco-data">${jsonText}</script>
<script>
(() => {
  ${inlineFigure}
  const data = JSON.parse(document.getElementById("eco-data").textContent);
  const byId = Object.fromEntries(data.cases.map((c) => [c.id, c]));
  const buttons = [...document.querySelectorAll("nav button[data-stage]")];
  const svgBox = document.getElementById("stage-svg");
  const statusEl = document.getElementById("stage-status");
  const titleEl = document.getElementById("stage-title");
  const noteEl = document.getElementById("stage-note");
  const metricsEl = document.getElementById("stage-metrics");
  const footEl = document.getElementById("stage-foot");
  const capLeft = document.getElementById("stage-cap-left");
  const capRight = document.getElementById("stage-cap-right");
  const playBtn = document.getElementById("toggle-play");
  const themeBtn = document.getElementById("toggle-theme");

  let activeIndex = 0;
  let phase = 0;
  let autoPlay = false;
  let lastSwitch = performance.now();
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function setFoot(c) {
    const base =
      c.verdict === "pass"
        ? "已查规则全部通过（0 项违例，0 项未决）。"
        : c.verdict === "fail"
          ? "检出 " + c.violations.length + " 项硬门禁违例：" + c.violations.map((v) => v.rule + "（" + v.target + "）").join("、") + "。"
          : "返回无法判定（" + c.unresolved.length + " 项未决）：" + c.unresolved.map((u) => u.reason + "（" + u.target + "）").join("、") + "。";
    const amp = c.reference_checks && c.reference_checks.ampacity_exceeded
      ? " 独立解析校核另见 DC-BUS-1 计算电流 " + c.current_a.toFixed(1) + " A 超过输入额定载流量 " + c.ampacity_a.toFixed(0) + " A（T04 full 未将该项列入硬门禁）。"
      : " 独立解析校核确认计算电流 " + c.current_a.toFixed(1) + " A 未超过额定载流量 " + c.ampacity_a.toFixed(0) + " A。";
    footEl.textContent = "";
    footEl.append(document.createTextNode(base + " "));
    const strong = document.createElement("strong");
    strong.textContent = "边界：";
    footEl.append(strong, document.createTextNode(amp.trim()));
  }

  function renderStage(idx) {
    activeIndex = (idx + stages.length) % stages.length;
    const [id, , heading, note] = stages[activeIndex];
    const c = byId[id];
    buttons.forEach((btn, i) => btn.setAttribute("aria-pressed", String(i === activeIndex)));
    svgBox.innerHTML = diagram(c, phase);
    statusEl.textContent = labels[c.verdict];
    statusEl.className = "status " + c.verdict;
    titleEl.textContent = heading;
    noteEl.textContent = note;
    metricsEl.innerHTML = screen(c)
      .map(([label, val, unit, sub, bad]) => {
        const cls = bad == null ? "indeterminate" : bad ? "fail" : "";
        return "<div><dt>" + label + "<small>" + sub + "</small></dt><dd class=\\"" + cls + "\\">" + val + " <span>" + unit + "</span></dd></div>";
      })
      .join("");
    capLeft.textContent = c.inventory.rack_model + " × " + c.inventory.rack_count + " · " + c.inventory.cdu_model;
    capRight.textContent = "HDR-N 压损 " + c.header_dp_kpa.toFixed(2) + " kPa · " + c.input_digest.slice(0, 17);
    setFoot(c);
  }

  buttons.forEach((btn, idx) => {
    btn.addEventListener("click", () => {
      autoPlay = false;
      playBtn.setAttribute("aria-pressed", "false");
      playBtn.textContent = "自动播放";
      lastSwitch = performance.now();
      renderStage(idx);
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight") {
      autoPlay = false;
      playBtn.setAttribute("aria-pressed", "false");
      playBtn.textContent = "自动播放";
      renderStage(activeIndex + 1);
    } else if (e.key === "ArrowLeft") {
      autoPlay = false;
      playBtn.setAttribute("aria-pressed", "false");
      playBtn.textContent = "自动播放";
      renderStage(activeIndex - 1);
    }
  });

  playBtn.addEventListener("click", () => {
    autoPlay = !autoPlay;
    playBtn.setAttribute("aria-pressed", String(autoPlay));
    playBtn.textContent = autoPlay ? "暂停轮播" : "自动播放";
    lastSwitch = performance.now();
  });

  themeBtn.addEventListener("click", () => {
    const dark = document.documentElement.getAttribute("data-theme") === "dark";
    if (dark) {
      document.documentElement.removeAttribute("data-theme");
      themeBtn.setAttribute("aria-pressed", "false");
      themeBtn.textContent = "深色视图";
    } else {
      document.documentElement.setAttribute("data-theme", "dark");
      themeBtn.setAttribute("aria-pressed", "true");
      themeBtn.textContent = "浅色视图";
    }
  });

  function tick(now) {
    if (!reducedMotion) {
      phase = (phase + 0.7) % 44;
      const c = byId[stages[activeIndex][0]];
      svgBox.innerHTML = diagram(c, phase);
      if (autoPlay && now - lastSwitch > 3600) {
        lastSwitch = now;
        renderStage(activeIndex + 1);
      }
    } else if (autoPlay && now - lastSwitch > 3600) {
      lastSwitch = now;
      renderStage(activeIndex + 1);
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
})();
</script>
</body>
</html>
`;
}

const raw = JSON.parse(await readFile(inputPath, "utf8"));
const publicData = pickPublicData(raw);
const css = await readFile(cssPath, "utf8");
const figureSrc = await readFile(figurePath, "utf8");
const html = buildHtml(publicData, css, figureSrc);

assertNoLocalPaths(JSON.stringify(publicData), "public cases.json");
assertNoLocalPaths(html, "public index.html");

await mkdir(outDir, { recursive: true });
await writeFile(
  path.join(outDir, "cases.json"),
  `${JSON.stringify(publicData, null, 2)}\n`,
  "utf8",
);
await writeFile(path.join(outDir, "index.html"), html, "utf8");
console.log(
  `Generated ${path.relative(root, outDir)}/{cases.json,index.html} (${publicData.cases.length} stages).`,
);
