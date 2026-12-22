#!/usr/bin/env bun
/**
 * Render website/public/experiments/native-eco/{native-eco.mp4,poster.png}
 * from the verified cases.json and website/lib/eco-figure.mjs using Headless Chrome CDP + ffmpeg.
 */

import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const outDir = path.join(root, "website/public/experiments/native-eco");
const casesPath = path.join(outDir, "cases.json");
const figurePath = path.join(root, "website/lib/eco-figure.mjs");
const CHROME_BIN =
  process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

const WIDTH = 1280;
const HEIGHT = 720;
const FPS = 24;
const FRAMES_PER_STAGE = 120; // 5.0 s per stage -> 25.0 s total

class CDPClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.id = 0;
    this.pending = new Map();
  }
  async connect() {
    await new Promise((resolve, reject) => {
      this.ws = new WebSocket(this.wsUrl);
      this.ws.onopen = () => resolve();
      this.ws.onerror = (e) => reject(e);
      this.ws.onmessage = (ev) => {
        const msg = JSON.parse(String(ev.data));
        if (msg.id && this.pending.has(msg.id)) {
          const { res, rej } = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          if (msg.error) rej(new Error(JSON.stringify(msg.error)));
          else res(msg.result);
        }
      };
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((res, rej) => {
      this.pending.set(id, { res, rej });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  close() {
    try {
      this.ws?.close();
    } catch {
      // ignore close error
    }
  }
}

async function launchChrome(port) {
  const userDataDir = `/tmp/texsys_eco_cdp_${process.pid}_${port}`;
  fs.rmSync(userDataDir, { recursive: true, force: true });
  const proc = spawn(
    CHROME_BIN,
    [
      "--headless=new",
      "--disable-gpu-sandbox",
      "--no-sandbox",
      `--remote-debugging-port=${port}`,
      `--user-data-dir=${userDataDir}`,
      `--window-size=${WIDTH},${HEIGHT}`,
      "--hide-scrollbars",
      "--force-device-scale-factor=1",
      "about:blank",
    ],
    { stdio: "ignore" },
  );

  let wsUrl = null;
  for (let attempt = 0; attempt < 60; attempt++) {
    try {
      const resp = await fetch(`http://127.0.0.1:${port}/json/list`);
      const targets = await resp.json();
      const page = targets.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
      if (page) {
        wsUrl = page.webSocketDebuggerUrl;
        break;
      }
    } catch {
      // retry polling CDP
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  if (!wsUrl) {
    proc.kill("SIGKILL");
    throw new Error("无法连接无头 Google Chrome CDP");
  }
  const cdp = new CDPClient(wsUrl);
  await cdp.connect();
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width: WIDTH,
    height: HEIGHT,
    deviceScaleFactor: 1,
    mobile: false,
  });
  return { proc, cdp, userDataDir };
}

function buildStageHtml(dataJson, figureSrc) {
  const inlineFigure = figureSrc.replace(/^export\s+/gm, "");
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<style>
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1280px;height:720px;overflow:hidden;background:#091724;color:#edf4fa;font:15px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
.frame{width:1280px;height:720px;padding:24px 32px 20px;display:flex;flex-direction:column;justify-content:space-between;background:radial-gradient(circle at 22% 18%,#122b44 0%,#091724 72%)}
.top{display:flex;align-items:center;justify-content:space-between;gap:16px;padding-bottom:14px;border-bottom:1px solid #2b445b}
.brand{display:flex;align-items:center;gap:10px;font-size:20px;font-weight:700;letter-spacing:-0.02em}
.brand svg{color:#83c5ff}
.kicker{font:12px/1.2 Menlo,Consolas,monospace;color:#9eb7cc;padding-left:12px;border-left:1px solid #2b445b;letter-spacing:0.06em}
.steps{display:flex;gap:8px}
.step{padding:6px 12px;border-radius:6px;border:1px solid #2b445b;background:#0e2236;color:#9eb7cc;font-size:13px;font-weight:600;display:flex;align-items:center;gap:6px}
.step b{font-family:Menlo,Consolas,monospace;font-size:12px}
.step.active{background:#1b3b59;border-color:#83c5ff;color:#ffffff;box-shadow:inset 0 -2px 0 #83c5ff}
.body{display:grid;grid-template-columns:760px 1fr;gap:22px;align-items:stretch;flex:1;padding:18px 0 14px;min-height:0}
.canvas-wrap{background:#0d2237;border:1px solid #2d4760;border-radius:10px;padding:12px 14px 10px;display:flex;flex-direction:column;justify-content:space-between}
.canvas-head{display:flex;justify-content:space-between;font:12px/1.3 Menlo,Consolas,monospace;color:#b8cde0;margin-bottom:6px}
.canvas-svg{flex:1;display:flex;align-items:center;justify-content:center}
.canvas-svg svg{width:100%;height:auto;max-height:430px;display:block}
.canvas-foot{display:flex;justify-content:space-between;font:12px/1.3 Menlo,Consolas,monospace;color:#9eb7cc;margin-top:6px}
.panel{background:#102438;border:1px solid #2d4760;border-radius:10px;padding:20px 22px;display:flex;flex-direction:column;justify-content:space-between}
.badge{display:inline-flex;align-items:center;gap:8px;font-size:14px;font-weight:700;padding:4px 12px;border-radius:999px;width:fit-content;border:1px solid currentColor}
.pass{color:#59e4b0;background:rgba(89,228,176,0.10)}
.fail{color:#ff886c;background:rgba(255,136,108,0.12)}
.indeterminate{color:#ffcf6a;background:rgba(255,207,106,0.12)}
h1{font-size:23px;line-height:1.35;margin:10px 0 6px;color:#ffffff;letter-spacing:-0.02em}
.desc{font-size:14px;line-height:1.55;color:#b8cde0;min-height:44px}
dl{margin-top:10px}
dl div{display:flex;align-items:center;justify-content:space-between;padding:8px 0;border-top:1px solid #2a4358}
dt{font-size:13px;color:#e4eef7}
dt small{display:block;font-size:11px;color:#8faac2}
dd{font:700 22px Menlo,Consolas,monospace;color:#ffffff}
dd span{font-size:12px;color:#8faac2;font-weight:500}
dd.fail{color:#ff886c;background:none;border:0;padding:0}
dd.indeterminate{color:#ffcf6a;background:none;border:0;padding:0}
.note-box{margin-top:8px;padding:10px 12px;border-radius:6px;background:#0a1b2b;border:1px solid #294156;font-size:12px;line-height:1.5;color:#c9daea}
.bottom{display:flex;align-items:center;justify-content:space-between;gap:16px;padding-top:10px;border-top:1px solid #2b445b;font-size:12px;color:#9eb7cc}
.bottom code{font-family:Menlo,Consolas,monospace;color:#d6e6f5}
</style>
</head>
<body>
<div class="frame">
  <div class="top">
    <div class="brand">
      <svg width="24" height="24" viewBox="0 0 28 28" aria-hidden="true"><path d="M2 24V4h6l6 11 6-11h6v20h-6V14l-6 11-6-11v10Z" fill="currentColor"/></svg>
      <span>TexSys</span>
      <span class="kicker">T04 原生工程变更实算 · 135 kW → 180 kW</span>
    </div>
    <div class="steps" id="steps"></div>
  </div>
  <div class="body">
    <div class="canvas-wrap">
      <div class="canvas-head">
        <span>FRC · TRC · EEO 同源交互图元</span>
        <span>正常：蓝/金 · 超限：红 · 未知：琥珀</span>
      </div>
      <div class="canvas-svg" id="svg-box"></div>
      <div class="canvas-foot">
        <span id="cap-left"></span>
        <span id="cap-right"></span>
      </div>
    </div>
    <div class="panel">
      <div>
        <div id="status-badge" class="badge"></div>
        <h1 id="stage-heading"></h1>
        <p class="desc" id="stage-desc"></p>
        <dl id="metrics"></dl>
      </div>
      <div class="note-box" id="diag-box"></div>
    </div>
  </div>
  <div class="bottom">
    <span id="digest-line"></span>
    <span>研究案例 · 基准物性与 9.0 L/min 限值为模型假设，不替代现场实测与工程签核</span>
  </div>
</div>
<script>
${inlineFigure}
const data = ${dataJson};
const byId = Object.fromEntries(data.cases.map((c) => [c.id, c]));
const stepsEl = document.getElementById("steps");
const svgBox = document.getElementById("svg-box");
const badgeEl = document.getElementById("status-badge");
const headingEl = document.getElementById("stage-heading");
const descEl = document.getElementById("stage-desc");
const metricsEl = document.getElementById("metrics");
const diagEl = document.getElementById("diag-box");
const capLeft = document.getElementById("cap-left");
const capRight = document.getElementById("cap-right");
const digestLine = document.getElementById("digest-line");

function diagText(c) {
  const head =
    c.verdict === "pass"
      ? "硬门禁：0 项违例，0 项未决。"
      : c.verdict === "fail"
        ? "硬门禁违例（" + c.violations.length + " 项）：" + c.violations.map((v) => v.rule + " @ " + v.target).join("；") + "。"
        : "未决阻断（" + c.unresolved.length + " 项）：" + c.unresolved.map((u) => u.reason + " @ " + u.target).join("；") + "。";
  const amp = c.reference_checks && c.reference_checks.ampacity_exceeded
    ? " 独立解析校核：DC-BUS-1 计算电流 " + c.current_a.toFixed(1) + " A > 额定 " + c.ampacity_a.toFixed(0) + " A（未入 T04 full 硬门禁）。"
    : " 独立解析校核：计算电流 " + c.current_a.toFixed(1) + " A ≤ 额定 " + c.ampacity_a.toFixed(0) + " A。";
  return head + amp;
}

window.__setFrame = function(stageIdx, phase) {
  const [id, , heading, note] = stages[stageIdx];
  const c = byId[id];
  stepsEl.innerHTML = stages
    .map((s, idx) => '<div class="step ' + (idx === stageIdx ? "active" : "") + '"><b>0' + (idx + 1) + '</b><span>' + s[1] + '</span></div>')
    .join("");
  svgBox.innerHTML = diagram(c, phase);
  badgeEl.className = "badge " + c.verdict;
  badgeEl.textContent = "0" + (stageIdx + 1) + " · " + labels[c.verdict];
  headingEl.textContent = heading;
  descEl.textContent = note;
  metricsEl.innerHTML = screen(c)
    .map(([label, val, unit, sub, bad]) => {
      const cls = bad == null ? "indeterminate" : bad ? "fail" : "";
      return '<div><dt>' + label + '<small>' + sub + '</small></dt><dd class="' + cls + '">' + val + ' <span>' + unit + '</span></dd></div>';
    })
    .join("");
  diagEl.textContent = diagText(c);
  capLeft.textContent = c.inventory.rack_model + " × " + c.inventory.rack_count + " · " + c.inventory.cdu_model;
  capRight.textContent = "HDR-N Ø" + c.header_diameter_mm + " mm · 压损 " + c.header_dp_kpa.toFixed(2) + " kPa";
  digestLine.innerHTML = "输入 <code>" + c.input_digest.slice(0, 19) + "</code> · 派生 <code>" + c.derivation_digest.slice(0, 19) + "</code>";
  return true;
};
window.__setFrame(0, 0);
</script>
</body>
</html>`;
}

const dataJson = fs.readFileSync(casesPath, "utf8");
const figureSrc = fs.readFileSync(figurePath, "utf8");
const stageHtml = buildStageHtml(dataJson, figureSrc);

const tmpRoot = `/tmp/texsys_native_eco_film_${process.pid}`;
const framesDir = path.join(tmpRoot, "frames");
fs.mkdirSync(framesDir, { recursive: true });
const stageHtmlPath = path.join(tmpRoot, "stage.html");
fs.writeFileSync(stageHtmlPath, stageHtml, "utf8");

const port = 9322 + (process.pid % 200);
let chrome;
try {
  chrome = await launchChrome(port);
  await chrome.cdp.send("Page.navigate", { url: `file://${stageHtmlPath}` });
  await new Promise((r) => setTimeout(r, 350));

  let frameIndex = 0;
  for (let stageIdx = 0; stageIdx < 5; stageIdx++) {
    for (let f = 0; f < FRAMES_PER_STAGE; f++) {
      const phase = ((f * 1.1) % 44).toFixed(2);
      await chrome.cdp.send("Runtime.evaluate", {
        expression: `window.__setFrame(${stageIdx}, ${phase})`,
        returnByValue: true,
      });
      const shot = await chrome.cdp.send("Page.captureScreenshot", { format: "png" });
      const buf = Buffer.from(shot.data, "base64");
      const frameFile = path.join(framesDir, `frame_${String(frameIndex).padStart(4, "0")}.png`);
      fs.writeFileSync(frameFile, buf);
      // Save upgrade stage midpoint as poster.png
      if (stageIdx === 1 && f === 24) {
        fs.writeFileSync(path.join(outDir, "poster.png"), buf);
      }
      frameIndex++;
    }
  }

  const mp4Path = path.join(outDir, "native-eco.mp4");
  const ff = spawnSync(
    "ffmpeg",
    [
      "-y",
      "-framerate",
      String(FPS),
      "-i",
      path.join(framesDir, "frame_%04d.png"),
      "-c:v",
      "libx264",
      "-pix_fmt",
      "yuv420p",
      "-crf",
      "22",
      "-movflags",
      "+faststart",
      mp4Path,
    ],
    { encoding: "utf8" },
  );
  if (ff.status !== 0) {
    throw new Error(`ffmpeg 编码失败：${ff.stderr}`);
  }
  console.log(`Rendered ${frameIndex} frames -> ${path.relative(root, mp4Path)} and poster.png`);
} finally {
  if (chrome) {
    chrome.cdp.close();
    chrome.proc.kill("SIGKILL");
    fs.rmSync(chrome.userDataDir, { recursive: true, force: true });
  }
  fs.rmSync(tmpRoot, { recursive: true, force: true });
}
