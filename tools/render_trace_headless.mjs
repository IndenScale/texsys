#!/usr/bin/env node
/**
 * Unified Headless Three.js PBR Engineering Trace Player.
 * Supports multi-act timelines: morphing massing/racks, interconnect links,
 * 3D MEP pipe sweep & U-bend detours, earthwork excavation & dynamic compaction,
 * concrete pour rise, steel/equipment hoisting with animated crane, IST thermal/power
 * commissioning flow, and pluggable Swiss frosted-glass HUDs (Pareto / Optimizer / 4D Gantt + Co-Sim).
 */

import fs from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const THREE_BUILD_DIR = path.join(REPO_ROOT, "node_modules", "three", "build");
const THREE_JSM_DIR = path.join(REPO_ROOT, "node_modules", "three", "examples", "jsm");

function parseArgs(argv) {
  const out = {
    width: "1920",
    height: "1080",
    fps: "24",
  };
  for (let i = 0; i < argv.length; i++) {
    const key = argv[i];
    if (key.startsWith("--") && i + 1 < argv.length) {
      out[key.slice(2)] = argv[++i];
    }
  }
  return out;
}

function loadPlaywright() {
  const candidates = [
    path.join(REPO_ROOT, "node_modules", "playwright"),
    path.join(path.dirname(process.execPath), "..", "lib", "node_modules", "playwright"),
  ];
  for (const mod of candidates) {
    if (fs.existsSync(mod)) return require(mod);
  }
  return require("playwright");
}

function findChromiumExecutable(playwrightPkg) {
  try {
    const defaultPath = playwrightPkg.chromium.executablePath();
    if (defaultPath && fs.existsSync(defaultPath)) return defaultPath;
  } catch {
    // fall through
  }
  const cacheDir = path.join(os.homedir(), "Library", "Caches", "ms-playwright");
  if (fs.existsSync(cacheDir)) {
    const entries = fs.readdirSync(cacheDir).sort().reverse();
    for (const dir of entries) {
      if (dir.startsWith("chromium-")) {
        const bin = path.join(
          cacheDir,
          dir,
          "chrome-mac-arm64",
          "Google Chrome for Testing.app",
          "Contents",
          "MacOS",
          "Google Chrome for Testing",
        );
        if (fs.existsSync(bin)) return bin;
      }
      if (dir.startsWith("chromium_headless_shell-")) {
        const bin = path.join(
          cacheDir,
          dir,
          "chrome-headless-shell-mac-arm64",
          "chrome-headless-shell",
        );
        if (fs.existsSync(bin)) return bin;
      }
    }
  }
  const sysChrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
  if (fs.existsSync(sysChrome)) return sysChrome;
  return undefined;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function buildTraceHtml(trace, opts) {
  const width = Number(opts.width) || 1920;
  const height = Number(opts.height) || 1080;
  const isDark = trace.theme === "dark";
  const hudMode = trace.hud_mode || "pareto";

  const bgCss = isDark ? "#0b1120" : "#eef2f6";
  const cardBg = isDark ? "rgba(15, 23, 42, 0.86)" : "rgba(255, 255, 255, 0.88)";
  const cardBorder = isDark ? "rgba(148, 163, 184, 0.24)" : "rgba(15, 23, 42, 0.14)";
  const textPrimary = isDark ? "#f8fafc" : "#0f172a";
  const textMuted = isDark ? "#94a3b8" : "#475569";
  const tileBg = isDark ? "rgba(30, 41, 59, 0.72)" : "rgba(241, 245, 249, 0.82)";

  const ganttPhasesHtml = (trace.gantt_phases || [])
    .map(
      (p) => `
      <div class="gantt-seg" data-start="${p.day_start}" data-end="${p.day_end}" style="flex:${Math.max(1, p.day_end - p.day_start)}">
        <div class="gantt-bar-bg">
          <div class="gantt-bar-fill" style="background:${escapeHtml(p.color)}"></div>
        </div>
        <div class="gantt-lbl">${escapeHtml(p.label)}</div>
      </div>`,
    )
    .join("");

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<script type="importmap">
{
  "imports": {
    "three": "/three/three.module.js",
    "three/addons/": "/three-addons/"
  }
}
</script>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: ${width}px; height: ${height}px; overflow: hidden;
    background: ${bgCss}; color: ${textPrimary};
    font-family: "PingFang SC", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }
  #stage { position: relative; width: 100%; height: 100%; }
  #webgl-wrap { position: absolute; inset: 0; width: 100%; height: 100%; }
  canvas#gl { display: block; width: 100%; height: 100%; }

  .glass {
    background: ${cardBg};
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border: 1px solid ${cardBorder};
    box-shadow: 0 22px 54px -18px rgba(15, 23, 42, 0.30);
  }

  /* Top-Left Stage Header */
  #header-card {
    position: absolute; top: 24px; left: 26px; z-index: 20;
    border-radius: 14px; padding: 14px 18px; min-width: 390px; max-width: 560px;
  }
  .hdr-top { display: flex; align-items: center; gap: 10px; }
  .act-pill {
    font-size: 11px; font-weight: 800; letter-spacing: 0.08em; text-transform: uppercase;
    padding: 3px 9px; border-radius: 999px; color: #fff; background: #0284c7;
  }
  .hdr-title { font-size: 18px; font-weight: 800; letter-spacing: -0.02em; }
  .hdr-sub { font-size: 12px; color: ${textMuted}; margin-top: 4px; font-weight: 500; }
  .hdr-stage-row {
    margin-top: 9px; display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding-top: 8px; border-top: 1px solid ${cardBorder};
  }
  #stage-label { font-size: 13px; font-weight: 700; color: ${textPrimary}; }
  #status-badge {
    font-size: 11px; font-weight: 800; padding: 3px 10px; border-radius: 6px;
    color: #fff; background: #0284c7; white-space: nowrap; font-family: ui-monospace, SFMono-Regular, monospace;
  }

  /* Optimizer Top Status Strip (Act 2) */
  #opt-strip {
    position: absolute; top: 24px; right: 26px; z-index: 20;
    border-radius: 12px; padding: 10px 16px; display: flex; gap: 18px; align-items: center;
  }
  .strip-metric { display: flex; flex-direction: column; }
  .strip-v { font-size: 16px; font-weight: 800; font-family: ui-monospace, SFMono-Regular, monospace; font-variant-numeric: tabular-nums; }
  .strip-k { font-size: 10px; font-weight: 700; color: ${textMuted}; text-transform: uppercase; letter-spacing: 0.06em; }

  /* Main Side Analytics Card */
  #analytics-card {
    position: absolute; right: 26px; top: ${hudMode === "optimizer" ? "96px" : "24px"};
    width: 448px; z-index: 20; border-radius: 16px; padding: 18px 20px;
    display: flex; flex-direction: column; gap: 12px;
  }
  .kpi-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
  .kpi-tile {
    background: ${tileBg}; border: 1px solid ${cardBorder}; border-radius: 10px; padding: 8px 10px;
  }
  .kpi-val {
    font-size: 18px; font-weight: 800; line-height: 1.15;
    font-family: ui-monospace, SFMono-Regular, monospace; font-variant-numeric: tabular-nums;
  }
  .kpi-lbl { font-size: 10px; font-weight: 700; color: ${textMuted}; margin-top: 3px; text-transform: uppercase; letter-spacing: 0.04em; }

  .chart-wrap {
    background: ${tileBg}; border: 1px solid ${cardBorder}; border-radius: 12px; padding: 10px 12px;
  }
  .chart-title {
    font-size: 11px; font-weight: 800; color: ${textMuted}; text-transform: uppercase;
    letter-spacing: 0.06em; margin-bottom: 6px; display: flex; justify-content: space-between;
  }
  canvas.hud-canvas { display: block; width: 100%; height: auto; }

  .log-box { display: flex; flex-direction: column; gap: 5px; }
  .log-item {
    display: flex; align-items: flex-start; gap: 8px; padding: 6px 8px; border-radius: 8px;
    font-size: 11.5px; line-height: 1.35; background: ${tileBg}; border: 1px solid ${cardBorder};
  }
  .log-tag {
    flex: 0 0 auto; font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 5px; color: #fff;
    font-family: ui-monospace, SFMono-Regular, monospace;
  }
  .tag-reject { background: #dc2626; }
  .tag-pass { background: #059669; }
  .tag-info { background: #0284c7; }
  .tag-warn { background: #d97706; }

  .check-list { display: flex; flex-direction: column; gap: 5px; }
  .check-row {
    display: flex; align-items: center; gap: 8px; font-size: 12px; line-height: 1.3;
    padding: 5px 8px; border-radius: 7px; background: ${tileBg};
  }
  .chk-dot {
    width: 16px; height: 16px; border-radius: 999px; display: inline-flex;
    align-items: center; justify-content: center; font-size: 10px; font-weight: 800; color: #fff; flex: 0 0 auto;
  }

  /* Bottom 4D Gantt Bar (Act 3) */
  #gantt-dock {
    position: absolute; left: 26px; right: 26px; bottom: 22px; z-index: 20;
    border-radius: 14px; padding: 12px 16px; display: flex; flex-direction: column; gap: 8px;
  }
  .gantt-head { display: flex; justify-content: space-between; align-items: center; font-size: 12px; font-weight: 700; }
  .gantt-track { position: relative; display: flex; gap: 6px; align-items: stretch; }
  .gantt-seg { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .gantt-bar-bg {
    height: 10px; border-radius: 999px; background: rgba(148, 163, 184, 0.28); overflow: hidden;
  }
  .gantt-bar-fill { height: 100%; width: 0%; border-radius: 999px; }
  .gantt-lbl { font-size: 10.5px; font-weight: 700; color: ${textMuted}; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  /* 3D Floating Callouts */
  #callout-layer { position: absolute; inset: 0; pointer-events: none; z-index: 15; overflow: hidden; }
  .callout-pill {
    position: absolute; transform: translate(-50%, -120%);
    padding: 5px 10px; border-radius: 8px; font-size: 11.5px; font-weight: 800;
    color: #fff; background: rgba(220, 38, 38, 0.94); border: 1px solid rgba(255, 255, 255, 0.45);
    box-shadow: 0 8px 20px rgba(0, 0, 0, 0.25); white-space: nowrap;
  }
  .callout-pill.tie { background: rgba(2, 132, 199, 0.94); }
  .callout-pill.warn { background: rgba(217, 119, 6, 0.94); }
  .callout-pill.pass { background: rgba(5, 150, 105, 0.94); }

  /* Subtle Brand Watermark */
  #brand-tag {
    position: absolute; left: 26px; bottom: ${hudMode === "gantt4d" ? "112px" : "22px"}; z-index: 18;
    font-size: 11px; font-weight: 700; letter-spacing: 0.05em; color: ${textMuted};
    padding: 5px 11px; border-radius: 999px;
  }
</style>
</head>
<body>
<div id="stage">
  <div id="webgl-wrap"><canvas id="gl" width="${width}" height="${height}"></canvas></div>
  <div id="callout-layer"></div>

  <div id="header-card" class="glass">
    <div class="hdr-top">
      <span class="act-pill">${escapeHtml(trace.act_badge || "TEXSYS SOLVER")}</span>
      <span class="hdr-title">${escapeHtml(trace.title_cn || trace.title_en || "AIDC Engineering Trace")}</span>
    </div>
    <div class="hdr-sub">${escapeHtml(trace.subtitle || "")}</div>
    <div class="hdr-stage-row">
      <span id="stage-label">Initializing...</span>
      <span id="status-badge">READY</span>
    </div>
  </div>

  ${
    hudMode === "optimizer"
      ? `<div id="opt-strip" class="glass">
           <div class="strip-metric"><span class="strip-v" id="st-clashes">--</span><span class="strip-k">Clashes</span></div>
           <div class="strip-metric"><span class="strip-v" id="st-overlap">--</span><span class="strip-k">Overlap m²</span></div>
           <div class="strip-metric"><span class="strip-v" id="st-copper">--</span><span class="strip-k">Copper Ratio</span></div>
           <div class="strip-metric"><span class="strip-v" id="st-dp">--</span><span class="strip-k">TCS ΔP kPa</span></div>
         </div>`
      : ""
  }

  <aside id="analytics-card" class="glass">
    <div class="kpi-row" id="kpi-row"></div>
    <div class="chart-wrap">
      <div class="chart-title">
        <span id="chart-title-l">${
          hudMode === "pareto"
            ? "PARETO FRONTIER (CAPEX × PUE × SCHEDULE)"
            : hudMode === "optimizer"
              ? "CONVERGENCE TRACE (CLASHES &amp; ΔP)"
              : "SITE &amp; COMMISSIONING TELEMETRY"
        }</span>
        <span id="chart-title-r"></span>
      </div>
      <canvas id="hud-chart" class="hud-canvas" width="406" height="205"></canvas>
    </div>
    <div id="hud-extra"></div>
  </aside>

  ${
    hudMode === "gantt4d"
      ? `<div id="gantt-dock" class="glass">
           <div class="gantt-head">
             <span id="gantt-wbs-text">WBS Schedule · Day 0 / 250</span>
             <span id="gantt-day-pill" style="font-family:ui-monospace,SFMono-Regular,monospace">DAY 000 / 250</span>
           </div>
           <div class="gantt-track" id="gantt-track">${ganttPhasesHtml}</div>
         </div>`
      : ""
  }

  <div id="brand-tag" class="glass">${escapeHtml(trace.brand_tag || "TEXSYS · PHYSICS-GROUNDED AIDC ENGINEERING SOLVER")}</div>
</div>

<script type="module">
import * as THREE from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { GTAOPass } from "three/addons/postprocessing/GTAOPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";

const TRACE = ${JSON.stringify(trace)};
const WIDTH = ${width};
const HEIGHT = ${height};
const IS_DARK = ${isDark ? "true" : "false"};
const HUD_MODE = ${JSON.stringify(hudMode)};
const TEXT_PRIMARY = ${JSON.stringify(textPrimary)};

function escHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
function lerp(a, b, t) { return a + (b - a) * t; }
function easeInOutCubic(t) { return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; }
function easeOutCubic(t) { return 1 - Math.pow(1 - t, 3); }

function toThree(p) {
  const wc = TRACE.world_center || [0, 0, 0];
  return new THREE.Vector3(p[0] - wc[0], p[2] - (wc[2] || 0), -(p[1] - wc[1]));
}

function sizeToThree(s) {
  return [Math.max(0.02, s[0]), Math.max(0.02, s[2]), Math.max(0.02, s[1])];
}

// --- WebGL Setup ---
const canvas = document.getElementById("gl");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true, powerPreference: "high-performance" });
renderer.setSize(WIDTH, HEIGHT, false);
renderer.setPixelRatio(1);
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = IS_DARK ? 1.12 : 1.06;
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;

const scene = new THREE.Scene();
const HAS_GROUND_TEX = Boolean(TRACE.ground_texture && TRACE.ground_texture.path);
const bgHex = IS_DARK ? 0x0b1120 : (HAS_GROUND_TEX ? 0xdbe3ec : 0xeef2f6);
scene.background = new THREE.Color(bgHex);
const span = TRACE.world_span || 120;
scene.fog = new THREE.FogExp2(bgHex, HAS_GROUND_TEX ? 0.00028 : (IS_DARK ? 0.0014 : 0.0011));

const pmrem = new THREE.PMREMGenerator(renderer);
const roomEnv = new RoomEnvironment();
scene.environment = pmrem.fromScene(roomEnv, 0.04).texture;
scene.environmentIntensity = IS_DARK ? 0.55 : 0.72;
roomEnv.dispose();
pmrem.dispose();

const hemi = new THREE.HemisphereLight(IS_DARK ? 0x93c5fd : 0xffffff, IS_DARK ? 0x1e293b : 0xcbd5e1, 0.58);
scene.add(hemi);

const sun = new THREE.DirectionalLight(0xfff5e4, 1.48);
sun.position.set(span * 0.65, span * 1.15, span * 0.55);
sun.castShadow = true;
sun.shadow.mapSize.set(HAS_GROUND_TEX ? 4096 : 2048, HAS_GROUND_TEX ? 4096 : 2048);
sun.shadow.bias = HAS_GROUND_TEX ? -0.00025 : -0.0004;
sun.shadow.camera.near = 1;
sun.shadow.camera.far = span * 4.5;
const sd = span * (HAS_GROUND_TEX ? 0.58 : 0.85);
sun.shadow.camera.left = -sd;
sun.shadow.camera.right = sd;
sun.shadow.camera.top = sd;
sun.shadow.camera.bottom = -sd;
scene.add(sun);

const rim = new THREE.DirectionalLight(0xbae6fd, 0.42);
rim.position.set(-span * 0.8, span * 0.55, -span * 0.75);
scene.add(rim);

function makeArchitecturalTileTexture(repeatX, repeatY, tileHex = "#eae7e0", groutHex = "#cbc7be") {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const g = c.getContext("2d");
  g.fillStyle = tileHex;
  g.fillRect(0, 0, 256, 256);
  g.strokeStyle = groutHex;
  g.lineWidth = 4;
  for (let i = 0; i <= 256; i += 64) {
    g.beginPath(); g.moveTo(i, 0); g.lineTo(i, 256); g.stroke();
    g.beginPath(); g.moveTo(0, i); g.lineTo(256, i); g.stroke();
  }
  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(repeatX, repeatY);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function makeRibbedPrecastTexture(repeatX, baseHex = "#eceae4", seamHex = "#d3cfc5") {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 128;
  const g = c.getContext("2d");
  g.fillStyle = baseHex;
  g.fillRect(0, 0, 256, 128);
  g.fillStyle = seamHex;
  for (let x = 0; x < 256; x += 32) {
    g.fillRect(x, 0, 3, 128);
  }
  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(repeatX, 1);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

const groundMat = new THREE.MeshStandardMaterial({
  color: IS_DARK ? 0x0f172a : 0xe2e8f0,
  roughness: 0.94,
  metalness: 0.02,
});
const groundMesh = new THREE.Mesh(new THREE.PlaneGeometry(span * 5, span * 5), groundMat);
groundMesh.rotation.x = -Math.PI / 2;
groundMesh.position.y = -0.06;
groundMesh.receiveShadow = true;
scene.add(groundMesh);

let groundTexPromise = Promise.resolve();
if (HAS_GROUND_TEX) {
  const gt = TRACE.ground_texture;
  groundTexPromise = new Promise((resolve) => {
    const loader = new THREE.TextureLoader();
    loader.load(
      "/ground-texture",
      (tex) => {
        tex.colorSpace = THREE.SRGBColorSpace;
        tex.anisotropy = 8;
        const orthoMat = new THREE.MeshStandardMaterial({
          map: tex,
          roughness: 0.94,
          metalness: 0.0,
          color: 0xffffff,
        });
        const orthoPlane = new THREE.Mesh(new THREE.PlaneGeometry(gt.width_m, gt.height_m), orthoMat);
        orthoPlane.rotation.x = -Math.PI / 2;
        orthoPlane.position.copy(toThree([gt.center[0], gt.center[1], gt.z_offset ?? -0.02]));
        orthoPlane.receiveShadow = true;
        scene.add(orthoPlane);
        resolve();
      },
      undefined,
      () => resolve(),
    );
  });
}

if (!HAS_GROUND_TEX) {
  const grid = new THREE.GridHelper(span * 2.2, 44, IS_DARK ? 0x334155 : 0x94a3b8, IS_DARK ? 0x1e293b : 0xdbe3ee);
  grid.position.y = -0.02;
  scene.add(grid);
}

const camera = new THREE.PerspectiveCamera(38, WIDTH / HEIGHT, Math.max(0.5, span * 0.004), span * 6);

// --- Parcel (Act 1) ---
if (TRACE.parcel) {
  const pc = TRACE.parcel;
  const o = pc.outer;
  const sb = pc.setback;
  const makeRectLoop = (b, yOff, color, dashed) => {
    const p0 = toThree([b[0], b[1], yOff]);
    const p1 = toThree([b[2], b[1], yOff]);
    const p2 = toThree([b[2], b[3], yOff]);
    const p3 = toThree([b[0], b[3], yOff]);
    const g = new THREE.BufferGeometry().setFromPoints([p0, p1, p2, p3, p0]);
    const m = dashed
      ? new THREE.LineDashedMaterial({ color, dashSize: 2.2, gapSize: 1.4, transparent: true, opacity: 0.85 })
      : new THREE.LineBasicMaterial({ color });
    const line = new THREE.Line(g, m);
    if (dashed) line.computeLineDistances();
    scene.add(line);
  };
  if (!HAS_GROUND_TEX) {
    const parcelW = o[2] - o[0];
    const parcelD = o[3] - o[1];
    const parcelPad = new THREE.Mesh(
      new THREE.BoxGeometry(parcelW, 0.08, parcelD),
      new THREE.MeshStandardMaterial({ color: IS_DARK ? 0x1e293b : 0xdce6f2, roughness: 0.9, metalness: 0.02 }),
    );
    parcelPad.position.copy(toThree([(o[0] + o[2]) * 0.5, (o[1] + o[3]) * 0.5, 0.02]));
    parcelPad.receiveShadow = true;
    scene.add(parcelPad);
  }
  makeRectLoop(o, HAS_GROUND_TEX ? 0.24 : 0.10, 0x334155, false);
  if (sb) makeRectLoop(sb, HAS_GROUND_TEX ? 0.28 : 0.12, 0xdc2626, true);

  if (pc.substation_pos) {
    const sp = toThree([pc.substation_pos[0], pc.substation_pos[1], 1.8]);
    const sub = new THREE.Mesh(
      new THREE.BoxGeometry(7.0, 3.6, 5.0),
      new THREE.MeshStandardMaterial({ color: 0xf59e0b, roughness: 0.4, metalness: 0.3 }),
    );
    sub.position.copy(sp);
    sub.castShadow = true;
    scene.add(sub);
  }
  if (pc.wind_vec) {
    const dir = toThree([pc.wind_vec[0], pc.wind_vec[1], 0]).normalize();
    for (let k = -1; k <= 1; k++) {
      const origin = toThree([o[0] - 10, (o[1] + o[3]) * 0.5 + k * 24, 3.5]);
      const arrow = new THREE.ArrowHelper(dir, origin, 14, 0x0284c7, 3.2, 1.8);
      scene.add(arrow);
    }
  }
}

// --- Static Boxes ---
const UNIT_BOX = new THREE.BoxGeometry(1, 1, 1);
const UNIT_EDGES = new THREE.EdgesGeometry(UNIT_BOX);

for (const sb of TRACE.static_boxes || []) {
  const sid = String(sb.id || "");
  const isArchShell = /^HALL-WALL|^AUX-HALL|^INV-BLDG|^BAY-COL|^PIL-|^EXISTING-SHELL/.test(sid);
  const isSlab = /SLAB/.test(sid);
  const baseColor = sb.white_model ? "#eceae4" : (isArchShell ? "#eae8e2" : (sb.color || "#94a3b8"));
  const matOpts = {
    color: new THREE.Color(baseColor),
    roughness: isArchShell || sb.white_model ? 0.84 : (sb.roughness ?? 0.65),
    metalness: isArchShell || sb.white_model ? 0.04 : (sb.metalness ?? 0.15),
    transparent: (sb.opacity ?? 1.0) < 0.99,
    opacity: sb.opacity ?? 1.0,
    depthWrite: (sb.opacity ?? 1.0) >= 0.99,
  };
  if (isSlab) {
    matOpts.map = makeArchitecturalTileTexture(Math.max(4, Math.round((sb.size?.[0] || 60) * 0.4)), Math.max(4, Math.round((sb.size?.[1] || 60) * 0.4)));
  } else if (/^HALL-WALL|^EXISTING-SHELL/.test(sid)) {
    matOpts.map = makeRibbedPrecastTexture(Math.max(2, Math.round(Math.max(sb.size?.[0] || 20, sb.size?.[1] || 20) / 16)));
  }
  const mat = new THREE.MeshStandardMaterial(matOpts);
  const mesh = new THREE.Mesh(UNIT_BOX, mat);
  mesh.position.copy(toThree(sb.pos));
  mesh.scale.set(...sizeToThree(sb.size));
  mesh.castShadow = sb.cast_shadow ?? true;
  mesh.receiveShadow = sb.receive_shadow ?? true;
  scene.add(mesh);
  if (sb.edges) {
    const line = new THREE.LineSegments(UNIT_EDGES, new THREE.LineBasicMaterial({ color: 0x334155, transparent: true, opacity: 0.35 }));
    mesh.add(line);
  }
}

// --- Action 1: Morph Entities ---
function attachPdkRackDetails(mesh, pdkKind) {
  if (!pdkKind) return;
  const addBox = (x, y, z, sx, sy, sz, hex, rough = 0.42, metal = 0.35) => {
    const m = new THREE.Mesh(
      UNIT_BOX,
      new THREE.MeshStandardMaterial({ color: hex, roughness: rough, metalness: metal }),
    );
    m.position.set(x, y, z);
    m.scale.set(sx, sy, sz);
    mesh.add(m);
  };
  const addCyl = (x, y, z, r, h, hex) => {
    const m = new THREE.Mesh(
      new THREE.CylinderGeometry(r, r, h, 10),
      new THREE.MeshStandardMaterial({ color: hex, roughness: 0.35, metalness: 0.45 }),
    );
    m.position.set(x, y, z);
    mesh.add(m);
  };
  if (pdkKind === "supermicro_h100_rack" || pdkKind === "supermicro_h200_rack" || pdkKind === "supermicro_b200_rack") {
    const trimHex = pdkKind === "supermicro_b200_rack" ? 0xf59e0b : (pdkKind === "supermicro_h200_rack" ? 0x06b6d4 : 0x3b82f6);
    addBox(0, -0.39, 0.505, 0.88, 0.10, 0.03, 0x0d9488, 0.38, 0.32); // 4U bottom In-Rack CDU
    addBox(0, 0.43, 0.505, 0.88, 0.06, 0.03, 0x65a30d, 0.38, 0.35);  // Top power shelf
    for (let i = 0; i < 8; i++) {
      const yy = -0.27 + i * 0.088;
      addBox(0, yy, 0.505, 0.86, 0.055, 0.025, trimHex, 0.32, 0.38); // 8 x 4U HGX server bezels
    }
    addCyl(-0.26, 0.0, -0.505, 0.05, 0.90, 0x0284c7); // Rear vertical Blue Supply CDM
    addCyl(0.26, 0.0, -0.505, 0.05, 0.90, 0xdc2626);  // Rear vertical Red Return CDM
  } else if (pdkKind === "nvl72_rack") {
    addBox(0, 0.38, 0.505, 0.88, 0.11, 0.03, 0x76b900, 0.34, 0.36);  // Top NVIDIA green fascia
    addBox(0, -0.37, 0.505, 0.88, 0.13, 0.03, 0x76b900, 0.34, 0.36); // Bottom NVIDIA green fascia
    addCyl(-0.26, 0.0, -0.505, 0.055, 0.92, 0x0284c7);
    addCyl(0.26, 0.0, -0.505, 0.055, 0.92, 0xdc2626);
  } else if (pdkKind === "switch_rack") {
    for (let i = 0; i < 4; i++) {
      addBox(0, -0.26 + i * 0.20, 0.505, 0.88, 0.07, 0.03, 0x76b900, 0.35, 0.40);
    }
  } else if (pdkKind === "cdu") {
    addBox(0, 0.42, 0.0, 0.92, 0.10, 0.92, 0x334155, 0.45, 0.40);
    addCyl(-0.26, 0.54, -0.18, 0.075, 0.16, 0x0284c7);
    addCyl(0.26, 0.54, -0.18, 0.075, 0.16, 0xdc2626);
    addBox(0, 0.16, 0.505, 0.52, 0.24, 0.03, 0x38bdf8, 0.3, 0.2);
  }
}

const morphActors = (TRACE.morph_entities || []).map((ent) => {
  const mat = new THREE.MeshStandardMaterial({
    color: 0x1e3a5f, roughness: 0.48, metalness: 0.18, transparent: true, opacity: 0.92,
  });
  const mesh = new THREE.Mesh(UNIT_BOX, mat);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  const edgeMat = new THREE.LineBasicMaterial({ color: 0x0f172a, transparent: true, opacity: 0.38 });
  const edges = new THREE.LineSegments(UNIT_EDGES, edgeMat);
  if (ent.edges !== false) mesh.add(edges);
  if (ent.pdk_kind) attachPdkRackDetails(mesh, ent.pdk_kind);
  scene.add(mesh);
  return { ent, mesh, mat, edgeMat };
});

// --- Action 2: Interconnect Link Entities ---
const linkActors = (TRACE.link_entities || []).map((lnk) => {
  const geom = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3()]);
  const mat = new THREE.LineBasicMaterial({ color: 0x06b6d4, transparent: true, opacity: 0.75 });
  const line = new THREE.Line(geom, mat);
  scene.add(line);
  return { lnk, geom, mat, line };
});

// --- Action 3: Dynamic Pipe Sweep Entities ---
function buildPipeSegmentMesh(radius, colorHex) {
  const group = new THREE.Group();
  const mat = new THREE.MeshStandardMaterial({ color: colorHex, roughness: 0.38, metalness: 0.32 });
  const cyl = new THREE.CylinderGeometry(radius, radius, 1, 10);
  const flangeMat = new THREE.MeshStandardMaterial({ color: 0x38bdf8, emissive: 0x0284c7, emissiveIntensity: 0.8 });
  const ringGeom = new THREE.TorusGeometry(radius * 1.45, radius * 0.28, 8, 18);
  const ring = new THREE.Mesh(ringGeom, flangeMat);
  ring.visible = false;
  scene.add(ring);
  scene.add(group);
  return { group, mat, cyl, ring, flangeMat };
}

const pipeActors = (TRACE.pipe_entities || []).map((p) => {
  const built = buildPipeSegmentMesh(p.radius || 0.14, p.color || "#0284c7");
  return { p, ...built, pool: [] };
});

function sampleKeyframedPts(keyframes, t) {
  if (!keyframes || keyframes.length === 0) return [];
  if (t <= keyframes[0].t) return keyframes[0].pts;
  const last = keyframes[keyframes.length - 1];
  if (t >= last.t) return last.pts;
  for (let i = 0; i < keyframes.length - 1; i++) {
    const a = keyframes[i];
    const b = keyframes[i + 1];
    if (t >= a.t && t <= b.t) {
      const u = easeInOutCubic((t - a.t) / Math.max(1e-5, b.t - a.t));
      return a.pts.map((pt, idx) => {
        const q = b.pts[idx] || pt;
        return [lerp(pt[0], q[0], u), lerp(pt[1], q[1], u), lerp(pt[2], q[2], u)];
      });
    }
  }
  return last.pts;
}

function updatePipeActor(actor, t) {
  const { p, group, mat, cyl, ring, pool } = actor;
  const t0 = p.t_start ?? 0;
  const t1 = p.t_end ?? t0 + 1;
  if (t < t0) {
    group.visible = false;
    ring.visible = false;
    return;
  }
  group.visible = true;
  const growth = clamp((t - t0) / Math.max(0.01, t1 - t0), 0, 1);
  const pts = sampleKeyframedPts(p.waypoints_keyframes, t).map(toThree);

  let totalLen = 0;
  const segs = [];
  for (let i = 0; i < pts.length - 1; i++) {
    const len = pts[i].distanceTo(pts[i + 1]);
    if (len > 1e-4) {
      segs.push({ a: pts[i], b: pts[i + 1], len });
      totalLen += len;
    }
  }
  let remain = totalLen * growth;
  const up = new THREE.Vector3(0, 1, 0);
  let lastTip = pts[0];
  let used = 0;
  for (const s of segs) {
    if (remain <= 1e-4) break;
    const drawLen = Math.min(s.len, remain);
    const frac = drawLen / s.len;
    const tip = new THREE.Vector3().lerpVectors(s.a, s.b, frac);
    const mid = new THREE.Vector3().lerpVectors(s.a, tip, 0.5);
    const dir = new THREE.Vector3().subVectors(tip, s.a).normalize();
    let m = pool[used];
    if (!m) {
      m = new THREE.Mesh(cyl, mat);
      m.castShadow = true;
      group.add(m);
      pool.push(m);
    }
    m.visible = true;
    m.scale.set(1, drawLen, 1);
    m.position.copy(mid);
    m.quaternion.setFromUnitVectors(up, dir);
    used += 1;
    lastTip = tip;
    remain -= drawLen;
  }
  for (let k = used; k < pool.length; k++) {
    pool[k].visible = false;
  }
  if (p.tie_in_pulse_t && t >= p.tie_in_pulse_t && t <= p.tie_in_pulse_t + 1.2) {
    const pu = (t - p.tie_in_pulse_t) / 1.2;
    ring.visible = true;
    ring.position.copy(lastTip);
    const sc = 1 + Math.sin(pu * Math.PI) * 1.1;
    ring.scale.setScalar(sc);
  } else {
    ring.visible = false;
  }
}

// --- Action 4: Excavation & Dynamic Compaction (Act 3) ---
let excActor = null;
if (TRACE.excavation) {
  const ex = TRACE.excavation;
  const b = ex.pit_bounds;
  const pw = b[2] - b[0];
  const pd = b[3] - b[1];
  const depth = b[4] || 2.8;
  const pitMat = new THREE.MeshStandardMaterial({ color: 0x78563a, roughness: 0.95, metalness: 0.02 });
  const pitMesh = new THREE.Mesh(UNIT_BOX, pitMat);
  const edge = new THREE.LineSegments(UNIT_EDGES, new THREE.LineBasicMaterial({ color: 0xd97706, transparent: true, opacity: 0.65 }));
  pitMesh.add(edge);
  pitMesh.visible = false;
  scene.add(pitMesh);

  const tamperCyl = new THREE.CylinderGeometry(0.95, 0.95, 1.8, 14);
  const ringGeo = new THREE.RingGeometry(1.0, 1.55, 24);
  ringGeo.rotateX(-Math.PI / 2);
  const tampActors = (ex.tamp_points || []).map((tp) => {
    const weight = new THREE.Mesh(tamperCyl, new THREE.MeshStandardMaterial({ color: 0x475569, metalness: 0.6, roughness: 0.35 }));
    const ring = new THREE.Mesh(ringGeo, new THREE.MeshBasicMaterial({ color: 0xf59e0b, side: THREE.DoubleSide, transparent: true, opacity: 0 }));
    const wp = toThree([tp[0], tp[1], 0.08]);
    weight.position.copy(wp);
    ring.position.copy(wp);
    weight.visible = false;
    ring.visible = false;
    scene.add(weight);
    scene.add(ring);
    return { x: tp[0], y: tp[1], tHit: tp[2], weight, ring };
  });
  excActor = { ex, b, pw, pd, depth, pitMesh, tampActors };
}

function updateExcavation(t) {
  if (!excActor) return;
  const { ex, b, pw, pd, depth, pitMesh, tampActors } = excActor;
  const p = clamp((t - ex.t_start) / Math.max(0.01, ex.t_end - ex.t_start), 0, 1);
  if (p > 0) {
    pitMesh.visible = true;
    const h = 0.12 + depth * easeInOutCubic(p);
    pitMesh.scale.set(pw, h, pd);
    // Keep top surface at -0.18m below finished grade so poured concrete foundations & underground utilities emerge cleanly above soil
    pitMesh.position.copy(toThree([(b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5, -0.18 - h * 0.5]));
  } else {
    pitMesh.visible = false;
  }
  for (const ta of tampActors) {
    const dt = t - ta.tHit;
    if (dt < -0.25) {
      ta.weight.visible = false;
      ta.ring.visible = false;
      continue;
    }
    if (dt < 0) {
      ta.weight.visible = true;
      const drop = (-dt / 0.25) * 9.0;
      const wp = toThree([ta.x, ta.y, 0.9 + drop]);
      ta.weight.position.copy(wp);
      ta.ring.visible = false;
    } else if (dt < 0.7) {
      const k = dt / 0.7;
      ta.weight.visible = true;
      const wp = toThree([ta.x, ta.y, 0.9 * (1 - k * 0.5)]);
      ta.weight.position.copy(wp);
      ta.weight.material.opacity = 1 - k;
      ta.weight.material.transparent = true;
      ta.ring.visible = true;
      ta.ring.scale.setScalar(1 + k * 4.5);
      ta.ring.material.opacity = (1 - k) * 0.85;
    } else {
      ta.weight.visible = false;
      ta.ring.visible = false;
    }
  }
}

// --- Action 5 & 6: Construction & USD Batches (pour_rise / hoist_drop / commission_flow) ---
const batchActors = (TRACE.construction_batches || []).map((batch) => {
  const mat = new THREE.MeshStandardMaterial({
    color: new THREE.Color(batch.color || "#64748b"),
    roughness: batch.layer_type === "mep" ? 0.35 : 0.62,
    metalness: batch.layer_type === "mep" ? 0.35 : batch.layer_type === "steel" ? 0.45 : 0.08,
    transparent: true,
    opacity: batch.opacity ?? 0.94,
    side: THREE.DoubleSide,
  });
  let obj;
  let zMin = 0;
  if (batch.mesh && batch.mesh.positions && batch.mesh.positions.length > 0) {
    const src = batch.mesh.positions;
    const converted = new Float32Array(src.length);
    const wc = TRACE.world_center || [0, 0, 0];
    const z0 = wc[2] || 0;
    for (let i = 0; i < src.length; i += 3) {
      converted[i] = src[i] - wc[0];
      converted[i + 1] = src[i + 2] - z0;
      converted[i + 2] = -(src[i + 1] - wc[1]);
    }
    const geom = new THREE.BufferGeometry();
    geom.setAttribute("position", new THREE.BufferAttribute(converted, 3));
    geom.computeVertexNormals();
    obj = new THREE.Mesh(geom, mat);
    obj.castShadow = true;
    obj.receiveShadow = true;
    zMin = (batch.mesh.z_min ?? 0) - z0;
  } else {
    const grp = new THREE.Group();
    let minBoxZ = Infinity;
    for (const bx of batch.boxes || []) {
      const m = new THREE.Mesh(UNIT_BOX, mat);
      m.position.copy(toThree(bx.pos));
      m.scale.set(...sizeToThree(bx.size));
      m.castShadow = true;
      m.receiveShadow = true;
      grp.add(m);
      minBoxZ = Math.min(minBoxZ, bx.pos[2] - bx.size[2] * 0.5);
    }
    obj = grp;
    zMin = Number.isFinite(minBoxZ) ? minBoxZ - ((TRACE.world_center || [0, 0, 0])[2] || 0) : 0;
  }
  obj.visible = false;
  scene.add(obj);

  const flowBeads = [];
  if (batch.commission_flow && batch.flow_path && batch.flow_path.length >= 2) {
    const beadGeo = new THREE.SphereGeometry(0.68, 12, 12);
    for (let k = 0; k < 6; k++) {
      const bm = new THREE.Mesh(
        beadGeo,
        new THREE.MeshBasicMaterial({ color: k % 2 === 0 ? 0x38bdf8 : 0xf97316 }),
      );
      bm.visible = false;
      scene.add(bm);
      flowBeads.push({ mesh: bm, offset: k / 6 });
    }
  }
  return { batch, obj, mat, zMin, flowBeads };
});

function updateBatches(t) {
  const commStart = TRACE.commissioning_start_t ?? 9999;
  const inComm = t >= commStart;
  const commElapsed = Math.max(0, t - commStart);
  const baseColor = new THREE.Color();
  const curedColor = new THREE.Color();

  for (const ba of batchActors) {
    const b = ba.batch;
    const t0 = b.t_start ?? 0;
    const t1 = b.t_end ?? t0 + 1;
    const targetOp = b.opacity ?? 0.94;

    if (b.action === "demolish") {
      if (t > t1) {
        ba.obj.visible = false;
        for (const fb of ba.flowBeads) fb.mesh.visible = false;
        continue;
      }
      ba.obj.visible = true;
      if (t < t0) {
        ba.obj.scale.set(1, 1, 1);
        ba.obj.position.y = 0;
        ba.mat.color.set(b.color || "#64748b");
        ba.mat.emissive.set(0x000000);
        ba.mat.emissiveIntensity = 0;
        ba.mat.opacity = targetOp;
        ba.mat.transparent = targetOp < 0.99;
      } else {
        const dp = clamp((t - t0) / Math.max(0.01, t1 - t0), 0, 1);
        const s = Math.max(0.04, 1.0 - 0.96 * easeInOutCubic(dp));
        ba.obj.scale.set(1, s, 1);
        ba.obj.position.y = ba.zMin * (1 - s);
        ba.mat.color.set(b.color || "#94a3b8");
        ba.mat.emissive.set(0xef4444);
        ba.mat.emissiveIntensity = 0.45 + 0.35 * Math.sin(t * 14);
        ba.mat.opacity = targetOp * clamp(1 - dp * 1.15, 0, 1);
        ba.mat.transparent = true;
      }
      for (const fb of ba.flowBeads) fb.mesh.visible = false;
      continue;
    }

    if (t < t0) {
      ba.obj.visible = false;
      for (const fb of ba.flowBeads) fb.mesh.visible = false;
      continue;
    }
    ba.obj.visible = true;
    const p = clamp((t - t0) / Math.max(0.01, t1 - t0), 0, 1);

    if (b.action === "pour_rise") {
      const s = 0.04 + 0.96 * easeInOutCubic(p);
      ba.obj.scale.set(1, s, 1);
      ba.obj.position.y = ba.zMin * (1 - s);
      baseColor.set(b.color || "#475569");
      curedColor.set(b.cured_color || "#cbd5e1");
      ba.mat.color.lerpColors(baseColor, curedColor, clamp((p - 0.35) / 0.65, 0, 1));
      ba.mat.opacity = targetOp;
      ba.mat.transparent = targetOp < 0.99;
    } else if (b.action === "hoist_drop") {
      const dropH = b.drop_height ?? 16.0;
      const ease = easeOutCubic(p);
      ba.obj.scale.set(1, 1, 1);
      ba.obj.position.y = dropH * (1 - ease);
      const op = targetOp * clamp(p / 0.16, 0, 1);
      ba.mat.opacity = op;
      ba.mat.transparent = op < 0.99;
    } else {
      ba.obj.scale.set(1, 1, 1);
      ba.obj.position.y = 0;
      ba.mat.opacity = targetOp * clamp(p / 0.22, 0, 1);
      ba.mat.transparent = ba.mat.opacity < 0.99;
    }

    if (inComm) {
      if (b.fade_at_commission !== undefined) {
        const fc = lerp(ba.mat.opacity, b.fade_at_commission, clamp(commElapsed / 0.6, 0, 1));
        ba.mat.opacity = fc;
        ba.mat.transparent = fc < 0.99;
      }
      if (b.layer_type === "mep" && b.commission_flow) {
        ba.mat.emissive.set(b.color || "#0284c7");
        ba.mat.emissiveIntensity = 0.32 + 0.25 * Math.sin(t * 7.5);
      }
    } else {
      ba.mat.emissive.set(0x000000);
      ba.mat.emissiveIntensity = 0;
    }

    for (const fb of ba.flowBeads) {
      if (inComm && b.flow_path && b.flow_path.length >= 2) {
        fb.mesh.visible = true;
        const fpos = (fb.offset + commElapsed * 0.45) % 1;
        const pts = b.flow_path;
        const segIdx = Math.min(pts.length - 2, Math.floor(fpos * (pts.length - 1)));
        const sub = fpos * (pts.length - 1) - segIdx;
        const ptA = toThree(pts[segIdx]);
        const ptB = toThree(pts[segIdx + 1]);
        fb.mesh.position.lerpVectors(ptA, ptB, sub);
      } else {
        fb.mesh.visible = false;
      }
    }
  }
}

// --- Animated Minimalist Tower Crane (Act 3) ---
let craneObj = null;
if (TRACE.crane) {
  const c = TRACE.crane;
  const grp = new THREE.Group();
  const base = toThree(c.base_pos || [0, 0, 0]);
  grp.position.copy(base);
  const steelMat = new THREE.MeshStandardMaterial({ color: 0xf59e0b, roughness: 0.4, metalness: 0.45 });
  const mastH = c.mast_height || 26;
  const mast = new THREE.Mesh(new THREE.BoxGeometry(1.4, mastH, 1.4), steelMat);
  mast.position.y = mastH * 0.5;
  mast.castShadow = true;
  grp.add(mast);

  const slew = new THREE.Group();
  slew.position.y = mastH;
  const jibL = c.jib_length || 44;
  const jib = new THREE.Mesh(new THREE.BoxGeometry(jibL, 1.1, 1.2), steelMat);
  jib.position.x = jibL * 0.32;
  jib.castShadow = true;
  slew.add(jib);
  const trolley = new THREE.Mesh(new THREE.BoxGeometry(1.4, 0.8, 1.4), new THREE.MeshStandardMaterial({ color: 0x1e293b }));
  slew.add(trolley);
  const cableMat = new THREE.LineBasicMaterial({ color: 0x0f172a });
  const cableGeom = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3(0, -10, 0)]);
  const cable = new THREE.Line(cableGeom, cableMat);
  trolley.add(cable);
  grp.add(slew);
  scene.add(grp);
  craneObj = { c, grp, slew, trolley, cableGeom, base };
}

function updateCrane(t) {
  if (!craneObj) return;
  const { c, grp, slew, trolley, cableGeom, base } = craneObj;
  if (t < c.t_active_start || t > c.t_active_end) {
    grp.visible = false;
    return;
  }
  grp.visible = true;
  const kfs = c.keyframes || [];
  let target = kfs.length ? toThree(kfs[0].target) : new THREE.Vector3();
  if (kfs.length >= 2) {
    const clampedT = clamp(t, kfs[0].t, kfs[kfs.length - 1].t);
    for (let i = 0; i < kfs.length - 1; i++) {
      if (clampedT >= kfs[i].t && clampedT <= kfs[i + 1].t) {
        const u = easeInOutCubic((clampedT - kfs[i].t) / Math.max(0.01, kfs[i + 1].t - kfs[i].t));
        target = new THREE.Vector3().lerpVectors(toThree(kfs[i].target), toThree(kfs[i + 1].target), u);
        break;
      }
    }
  }
  const dx = target.x - base.x;
  const dz = target.z - base.z;
  const yaw = Math.atan2(-dz, dx);
  slew.rotation.y = yaw;
  const dist = Math.min(c.jib_length * 0.76, Math.hypot(dx, dz));
  trolley.position.set(dist, -0.5, 0);
  const mastTop = base.y + (c.mast_height || 26);
  const dropY = Math.max(2.0, mastTop - target.y);
  cableGeom.setFromPoints([new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, -dropY, 0)]);
}

// --- Clash Spheres & 3D Callouts ---
const eventActors = (TRACE.events || []).map((ev) => {
  let sphere = null;
  if (ev.kind === "clash" || ev.kind === "tie_in") {
    const geo = new THREE.SphereGeometry(ev.radius || 0.75, 16, 16);
    const mat = new THREE.MeshStandardMaterial({
      color: ev.kind === "clash" ? 0xef4444 : 0x0ea5e9,
      emissive: ev.kind === "clash" ? 0xdc2626 : 0x0284c7,
      emissiveIntensity: 1.4,
      transparent: true,
      opacity: 0.78,
    });
    sphere = new THREE.Mesh(geo, mat);
    sphere.position.copy(toThree(ev.pos));
    sphere.visible = false;
    scene.add(sphere);
  }
  let pill = null;
  if (ev.text) {
    pill = document.createElement("div");
    pill.className = "callout-pill " + (ev.kind === "tie_in" ? "tie" : ev.kind === "warn" ? "warn" : ev.kind === "pass" ? "pass" : "");
    pill.textContent = ev.text;
    pill.style.display = "none";
    document.getElementById("callout-layer").appendChild(pill);
  }
  return { ev, sphere, pill };
});

function updateEvents(t) {
  const proj = new THREE.Vector3();
  for (const ea of eventActors) {
    const ev = ea.ev;
    const active = t >= ev.t_start && t <= ev.t_end;
    if (ea.sphere) {
      ea.sphere.visible = active;
      if (active) {
        const pulse = 0.85 + 0.35 * Math.sin(t * 10);
        ea.sphere.scale.setScalar(pulse);
      }
    }
    if (ea.pill) {
      if (!active) {
        ea.pill.style.display = "none";
      } else {
        proj.copy(toThree(ev.pos));
        proj.project(camera);
        if (proj.z > 1) {
          ea.pill.style.display = "none";
        } else {
          const sx = clamp((proj.x * 0.5 + 0.5) * WIDTH, 140, WIDTH - 500);
          const sy = clamp((-proj.y * 0.5 + 0.5) * HEIGHT, 120, HEIGHT - 135);
          ea.pill.style.display = "block";
          ea.pill.style.left = sx.toFixed(1) + "px";
          ea.pill.style.top = sy.toFixed(1) + "px";
        }
      }
    }
  }
}

// --- Interpolate Keyframes for Morph & Links ---
function updateMorphAndLinks(t) {
  const tmpA = new THREE.Color();
  const tmpB = new THREE.Color();

  for (const ma of morphActors) {
    const kfs = ma.ent.keyframes || [];
    if (kfs.length === 0) continue;
    let a = kfs[0];
    let b = kfs[0];
    let u = 0;
    if (t >= kfs[kfs.length - 1].t) {
      a = b = kfs[kfs.length - 1];
      u = 1;
    } else {
      for (let i = 0; i < kfs.length - 1; i++) {
        if (t >= kfs[i].t && t <= kfs[i + 1].t) {
          a = kfs[i];
          b = kfs[i + 1];
          u = easeInOutCubic((t - a.t) / Math.max(1e-5, b.t - a.t));
          break;
        }
      }
    }
    const pos = [lerp(a.pos[0], b.pos[0], u), lerp(a.pos[1], b.pos[1], u), lerp(a.pos[2], b.pos[2], u)];
    const sz = [lerp(a.size[0], b.size[0], u), lerp(a.size[1], b.size[1], u), lerp(a.size[2], b.size[2], u)];
    const op = lerp(a.opacity ?? 0.92, b.opacity ?? 0.92, u);
    const state = u > 0.35 ? (b.state || "normal") : (a.state || "normal");

    ma.mesh.visible = op > 0.02;
    ma.mesh.position.copy(toThree(pos));
    ma.mesh.scale.set(...sizeToThree(sz));
    tmpA.set(a.color || "#1e3a5f");
    tmpB.set(b.color || "#1e3a5f");
    ma.mat.color.lerpColors(tmpA, tmpB, u);
    ma.mat.opacity = op;
    ma.mat.transparent = op < 0.99;

    if (state === "reject") {
      ma.mat.color.set(0xdc2626);
      ma.mat.emissive.set(0xb91c1c);
      ma.mat.emissiveIntensity = 0.45 + 0.35 * Math.sin(t * 14);
      ma.edgeMat.color.set(0xfef2f2);
      ma.edgeMat.opacity = 0.95;
    } else if (state === "winner") {
      ma.mat.emissive.set(0x059669);
      ma.mat.emissiveIntensity = 0.26;
      ma.edgeMat.color.set(0x34d399);
      ma.edgeMat.opacity = 0.9;
    } else if (state === "highlight") {
      ma.mat.emissive.set(0x0284c7);
      ma.mat.emissiveIntensity = 0.22;
      ma.edgeMat.color.set(0x38bdf8);
      ma.edgeMat.opacity = 0.8;
    } else {
      ma.mat.emissive.set(0x000000);
      ma.mat.emissiveIntensity = 0;
      ma.edgeMat.color.set(0x0f172a);
      ma.edgeMat.opacity = 0.32;
    }
  }

  for (const la of linkActors) {
    const kfs = la.lnk.keyframes || [];
    if (kfs.length === 0) continue;
    let a = kfs[0];
    let b = kfs[0];
    let u = 0;
    if (t >= kfs[kfs.length - 1].t) {
      a = b = kfs[kfs.length - 1];
      u = 1;
    } else {
      for (let i = 0; i < kfs.length - 1; i++) {
        if (t >= kfs[i].t && t <= kfs[i + 1].t) {
          a = kfs[i];
          b = kfs[i + 1];
          u = easeInOutCubic((t - a.t) / Math.max(1e-5, b.t - a.t));
          break;
        }
      }
    }
    const p0 = [lerp(a.p0[0], b.p0[0], u), lerp(a.p0[1], b.p0[1], u), lerp(a.p0[2], b.p0[2], u)];
    const p1 = [lerp(a.p1[0], b.p1[0], u), lerp(a.p1[1], b.p1[1], u), lerp(a.p1[2], b.p1[2], u)];
    la.geom.setFromPoints([toThree(p0), toThree(p1)]);
    tmpA.set(a.color || "#06b6d4");
    tmpB.set(b.color || "#06b6d4");
    la.mat.color.lerpColors(tmpA, tmpB, u);
    la.mat.opacity = lerp(a.opacity ?? 0.7, b.opacity ?? 0.7, u);
  }
}

function updateCamera(t) {
  const kfs = TRACE.camera_keyframes || [];
  if (kfs.length === 0) return;
  let a = kfs[0];
  let b = kfs[0];
  let u = 0;
  if (t >= kfs[kfs.length - 1].t) {
    a = b = kfs[kfs.length - 1];
    u = 1;
  } else {
    for (let i = 0; i < kfs.length - 1; i++) {
      if (t >= kfs[i].t && t <= kfs[i + 1].t) {
        a = kfs[i];
        b = kfs[i + 1];
        u = easeInOutCubic((t - a.t) / Math.max(1e-5, b.t - a.t));
        break;
      }
    }
  }
  const pos = new THREE.Vector3().lerpVectors(toThree(a.pos), toThree(b.pos), u);
  const tgt = new THREE.Vector3().lerpVectors(toThree(a.target), toThree(b.target), u);
  camera.fov = lerp(a.fov || 38, b.fov || 38, u);
  camera.updateProjectionMatrix();
  camera.position.copy(pos);
  camera.lookAt(tgt);
}

// --- HUD Canvas Renderers ---
const hudCanvas = document.getElementById("hud-chart");
const ctx = hudCanvas.getContext("2d");

function drawParetoChart(hf) {
  const ds = TRACE.pareto_dataset;
  if (!ds || !ds.points) return;
  const W = hudCanvas.width;
  const H = hudCanvas.height;
  ctx.clearRect(0, 0, W, H);

  const pts = ds.points;
  const xs = pts.map((p) => p.x);
  const ys = pts.map((p) => p.y);
  const minX = Math.min(...xs) - 3;
  const maxX = Math.max(...xs) + 3;
  const minY = Math.min(...ys) - 0.015;
  const maxY = Math.max(...ys) + 0.02;

  const pad = { l: 42, r: 14, t: 12, b: 26 };
  const px = (v) => pad.l + ((v - minX) / Math.max(1e-6, maxX - minX)) * (W - pad.l - pad.r);
  const py = (v) => H - pad.b - ((v - minY) / Math.max(1e-6, maxY - minY)) * (H - pad.t - pad.b);

  // Grid & axes
  ctx.strokeStyle = IS_DARK ? "rgba(148,163,184,0.22)" : "rgba(15,23,42,0.12)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 0; i <= 3; i++) {
    const yy = pad.t + (i / 3) * (H - pad.t - pad.b);
    ctx.moveTo(pad.l, yy);
    ctx.lineTo(W - pad.r, yy);
  }
  ctx.stroke();

  ctx.fillStyle = IS_DARK ? "#94a3b8" : "#64748b";
  ctx.font = "600 10px ui-monospace, SFMono-Regular, monospace";
  ctx.fillText(maxY.toFixed(2), 4, pad.t + 8);
  ctx.fillText(minY.toFixed(2), 4, H - pad.b);
  ctx.fillText(ds.x_label || "CAPEX $M", W - 76, H - 6);

  const reveal = Math.min(pts.length, hf.pareto_reveal_count ?? pts.length);
  const slowRejectSet = new Set(hf.pareto_slow_reject_idxs || []);

  // Pareto frontier curve among revealed feasible points
  const frontierPts = pts
    .slice(0, reveal)
    .filter((p, idx) => p.feasible && p.pareto && !slowRejectSet.has(idx))
    .sort((a, b) => a.x - b.x);
  if (frontierPts.length >= 2) {
    ctx.strokeStyle = "#059669";
    ctx.lineWidth = 2.0;
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    frontierPts.forEach((p, idx) => {
      if (idx === 0) ctx.moveTo(px(p.x), py(p.y));
      else ctx.lineTo(px(p.x), py(p.y));
    });
    ctx.stroke();
    ctx.setLineDash([]);
  }

  for (let i = 0; i < reveal; i++) {
    const p = pts[i];
    const x = px(p.x);
    const y = py(p.y);
    const isSlowRej = slowRejectSet.has(i);
    if (!p.feasible || isSlowRej) {
      ctx.strokeStyle = "#dc2626";
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.moveTo(x - 3.5, y - 3.5);
      ctx.lineTo(x + 3.5, y + 3.5);
      ctx.moveTo(x + 3.5, y - 3.5);
      ctx.lineTo(x - 3.5, y + 3.5);
      ctx.stroke();
    } else {
      ctx.fillStyle = p.winner ? "#059669" : p.pareto ? "#10b981" : "#0284c7";
      ctx.beginPath();
      ctx.arc(x, y, p.winner ? 5.2 : p.pareto ? 4.2 : 3.2, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  if (hf.pareto_active_idx !== undefined && hf.pareto_active_idx >= 0 && hf.pareto_active_idx < pts.length) {
    const ap = pts[hf.pareto_active_idx];
    const ax = px(ap.x);
    const ay = py(ap.y);
    ctx.strokeStyle = slowRejectSet.has(hf.pareto_active_idx) || !ap.feasible ? "#dc2626" : "#059669";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.arc(ax, ay, 8.5, 0, Math.PI * 2);
    ctx.stroke();
  }
  document.getElementById("chart-title-r").textContent = reveal + "/" + pts.length + " EVAL";
}

function drawOptimizerChart(hf) {
  const frames = TRACE.hud_frames || [];
  const W = hudCanvas.width;
  const H = hudCanvas.height;
  ctx.clearRect(0, 0, W, H);
  const pad = { l: 38, r: 16, t: 26, b: 24 };

  const curIdx = frames.indexOf(hf);
  const slice = frames.slice(0, Math.max(1, curIdx + 1)).filter((f) => f.conv_point);
  const maxT = TRACE.duration_sec || 14;
  const px = (tVal) => pad.l + (tVal / maxT) * (W - pad.l - pad.r);
  const pyClash = (c) => H - pad.b - (clamp(c, 0, 8) / 8) * (H - pad.t - pad.b);
  const pyCopper = (pct) => H - pad.b - (clamp(pct, 0, 100) / 100) * (H - pad.t - pad.b);

  ctx.strokeStyle = IS_DARK ? "rgba(148,163,184,0.22)" : "rgba(15,23,42,0.12)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 0; i <= 3; i++) {
    const yy = pad.t + (i / 3) * (H - pad.t - pad.b);
    ctx.moveTo(pad.l, yy);
    ctx.lineTo(W - pad.r, yy);
  }
  ctx.stroke();

  if (slice.length >= 1) {
    // Copper ratio blue line
    ctx.strokeStyle = "#0284c7";
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    slice.forEach((f, idx) => {
      const x = px(f.t);
      const y = pyCopper(f.conv_point.copper_pct);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Clash count crimson line
    ctx.strokeStyle = "#dc2626";
    ctx.lineWidth = 2.6;
    ctx.beginPath();
    slice.forEach((f, idx) => {
      const x = px(f.t);
      const y = pyClash(f.conv_point.clashes);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
  }

  ctx.fillStyle = "#dc2626";
  ctx.font = "700 10.5px ui-monospace, SFMono-Regular, monospace";
  ctx.fillText("CLASHES", pad.l + 4, pad.t + 10);
  ctx.fillStyle = "#0284c7";
  ctx.fillText("COPPER REACH %", pad.l + 80, pad.t + 10);
  document.getElementById("chart-title-r").textContent = "ITER CONVERGENCE";
}

function drawCosimOrProgressChart(hf) {
  const W = hudCanvas.width;
  const H = hudCanvas.height;
  ctx.clearRect(0, 0, W, H);
  const cs = TRACE.cosim_dataset;
  const cursor = hf.cosim_cursor ?? -1;

  if (!cs || cursor < 0) {
    // Draw phase progress bar summary before commissioning
    const phases = TRACE.gantt_phases || [];
    const curDay = hf.gantt_day ?? 0;
    const padL = 10;
    const rowH = 26;
    ctx.font = "700 11px PingFang SC, sans-serif";
    phases.forEach((ph, idx) => {
      const y = 14 + idx * rowH;
      const pct = clamp((curDay - ph.day_start) / Math.max(1, ph.day_end - ph.day_start), 0, 1);
      ctx.fillStyle = IS_DARK ? "#cbd5e1" : "#334155";
      ctx.fillText(ph.label, padL, y + 12);
      ctx.fillStyle = IS_DARK ? "rgba(148,163,184,0.2)" : "rgba(15,23,42,0.1)";
      ctx.fillRect(160, y + 3, W - 218, 10);
      ctx.fillStyle = ph.color;
      ctx.fillRect(160, y + 3, (W - 218) * pct, 10);
      ctx.fillStyle = IS_DARK ? "#94a3b8" : "#64748b";
      ctx.font = "700 10.5px ui-monospace, SFMono-Regular, monospace";
      ctx.fillText(Math.round(pct * 100) + "%", W - 46, y + 12);
      ctx.font = "700 11px PingFang SC, sans-serif";
    });
    document.getElementById("chart-title-r").textContent = "CRITICAL PATH";
    return;
  }

  // Real co-sim trajectory waveform during IST commissioning
  const pad = { l: 40, r: 14, t: 18, b: 26 };
  const nMax = Math.min(cs.times_s.length, Math.max(2, cursor));
  const maxT = cs.times_s[cs.times_s.length - 1] || 360;
  const minTemp = 26;
  const maxTemp = 68;
  const px = (ts) => pad.l + (ts / maxT) * (W - pad.l - pad.r);
  const py = (temp) => H - pad.b - ((clamp(temp, minTemp, maxTemp) - minTemp) / (maxTemp - minTemp)) * (H - pad.t - pad.b);

  ctx.strokeStyle = IS_DARK ? "rgba(148,163,184,0.22)" : "rgba(15,23,42,0.12)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  [35, 45, 55, 65].forEach((val) => {
    ctx.moveTo(pad.l, py(val));
    ctx.lineTo(W - pad.r, py(val));
  });
  ctx.stroke();

  // Max TCS 45C limit dashed
  ctx.strokeStyle = "#d97706";
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.moveTo(pad.l, py(cs.max_tcs_limit_c || 45));
  ctx.lineTo(W - pad.r, py(cs.max_tcs_limit_c || 45));
  ctx.stroke();
  ctx.setLineDash([]);

  // Rack peak temp (orange)
  ctx.strokeStyle = "#ea580c";
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  for (let i = 0; i < nMax; i++) {
    const x = px(cs.times_s[i]);
    const y = py(cs.rack_c[i]);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.stroke();

  // TCS supply temp (blue)
  ctx.strokeStyle = "#0284c7";
  ctx.lineWidth = 2.4;
  ctx.beginPath();
  for (let i = 0; i < nMax; i++) {
    const x = px(cs.times_s[i]);
    const y = py(cs.tcs_supply_c[i]);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.stroke();

  ctx.fillStyle = "#0284c7";
  ctx.font = "700 10px ui-monospace, SFMono-Regular, monospace";
  ctx.fillText("TCS " + cs.tcs_supply_c[nMax - 1].toFixed(1) + "°C", pad.l + 4, pad.t + 10);
  ctx.fillStyle = "#ea580c";
  ctx.fillText("RACK " + cs.rack_c[nMax - 1].toFixed(1) + "°C", pad.l + 100, pad.t + 10);
  ctx.fillStyle = "#64748b";
  ctx.fillText("0s -> " + Math.round(cs.times_s[nMax - 1]) + "s", W - 82, H - 6);
  document.getElementById("chart-title-r").textContent = "10s OUTAGE CO-SIM";
}

function updateHud(t) {
  const frames = TRACE.hud_frames || [];
  if (frames.length === 0) return;
  let hf = frames[0];
  let hfIdx = 0;
  for (let i = 0; i < frames.length; i++) {
    if (frames[i].t <= t + 1e-4) {
      hf = frames[i];
      hfIdx = i;
    }
  }
  document.getElementById("stage-label").textContent = hf.stage_label || "";
  const badge = document.getElementById("status-badge");
  badge.textContent = hf.badge_text || "ACTIVE";
  badge.style.background = hf.badge_color || "#0284c7";

  const kpiRow = document.getElementById("kpi-row");
  kpiRow.innerHTML = (hf.kpis || [])
    .slice(0, 3)
    .map(
      (k) =>
        '<div class="kpi-tile"><div class="kpi-val" style="color:' +
        escHtml(k.color || TEXT_PRIMARY) +
        '">' +
        escHtml(k.value) +
        '</div><div class="kpi-lbl">' +
        escHtml(k.label) +
        "</div></div>",
    )
    .join("");

  if (HUD_MODE === "pareto") {
    drawParetoChart(hf);
    const logs = frames
      .slice(0, hfIdx + 1)
      .filter((f) => f.log_entry)
      .slice(-4)
      .reverse();
    document.getElementById("hud-extra").innerHTML =
      '<div class="log-box">' +
      logs
        .map(
          (f) =>
            '<div class="log-item"><span class="log-tag tag-' +
            escHtml(f.log_entry.status || "info") +
            '">' +
            escHtml(f.log_entry.tag) +
            "</span><span>" +
            escHtml(f.log_entry.text) +
            "</span></div>",
        )
        .join("") +
      "</div>";
  } else if (HUD_MODE === "optimizer") {
    drawOptimizerChart(hf);
    if (hf.conv_point) {
      document.getElementById("st-clashes").textContent = String(hf.conv_point.clashes);
      document.getElementById("st-clashes").style.color = hf.conv_point.clashes > 0 ? "#dc2626" : "#059669";
      document.getElementById("st-overlap").textContent = Number(hf.conv_point.overlap || 0).toFixed(2);
      document.getElementById("st-copper").textContent = Number(hf.conv_point.copper_pct || 0).toFixed(0) + "%";
      document.getElementById("st-dp").textContent = Number(hf.conv_point.dp_kpa || 0).toFixed(1);
    }
    const chks = hf.checklist || [];
    document.getElementById("hud-extra").innerHTML =
      '<div class="check-list">' +
      chks
        .map((c) => {
          const bg = c.status === "pass" ? "#059669" : c.status === "warn" ? "#d97706" : "#dc2626";
          const sym = c.status === "pass" ? "✓" : c.status === "warn" ? "!" : "✕";
          return (
            '<div class="check-row"><span class="chk-dot" style="background:' +
            bg +
            '">' +
            sym +
            "</span><span>" +
            escHtml(c.text) +
            "</span></div>"
          );
        })
        .join("") +
      "</div>";
  } else {
    drawCosimOrProgressChart(hf);
    const curDay = Math.round(hf.gantt_day ?? 0);
    document.getElementById("gantt-day-pill").textContent = "DAY " + String(curDay).padStart(3, "0") + " / 250";
    document.getElementById("gantt-wbs-text").textContent = hf.active_wbs || "";
    const segs = document.querySelectorAll(".gantt-seg");
    segs.forEach((seg) => {
      const s0 = Number(seg.getAttribute("data-start"));
      const s1 = Number(seg.getAttribute("data-end"));
      const pct = clamp((curDay - s0) / Math.max(1, s1 - s0), 0, 1) * 100;
      seg.querySelector(".gantt-bar-fill").style.width = pct.toFixed(1) + "%";
    });
    const chks = hf.checklist || [];
    document.getElementById("hud-extra").innerHTML =
      '<div class="check-list">' +
      chks
        .map((c) => {
          const bg = c.status === "pass" ? "#059669" : c.status === "warn" ? "#d97706" : "#0284c7";
          const sym = c.status === "pass" ? "✓" : c.status === "warn" ? "!" : "▸";
          return (
            '<div class="check-row"><span class="chk-dot" style="background:' +
            bg +
            '">' +
            sym +
            "</span><span>" +
            escHtml(c.text) +
            "</span></div>"
          );
        })
        .join("") +
      "</div>";
  }
}

// --- High-Density Instanced Industrial Arrays ---
const UNIT_CYL = new THREE.CylinderGeometry(0.44, 0.46, 1, 14);
const UNIT_CYL_X = new THREE.CylinderGeometry(0.5, 0.5, 1, 14);
UNIT_CYL_X.rotateZ(Math.PI / 2);

const instancedArrayActors = (TRACE.instanced_arrays || []).map((arr) => {
  const items = arr.instances || [];
  const count = items.length;
  const parts = [];
  if (count === 0) return { arr, items, parts };

  const makePart = (geom, hex, rough, metal, offFn, scaleFn) => {
    const mat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(hex),
      roughness: rough,
      metalness: metal,
      transparent: (arr.opacity ?? 0.98) < 0.99,
      opacity: arr.opacity ?? 0.98,
    });
    const im = new THREE.InstancedMesh(geom, mat, count);
    im.castShadow = true;
    im.receiveShadow = true;
    im.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    scene.add(im);
    parts.push({ im, mat, offFn, scaleFn });
  };

  const kind = arr.kind || "chiller";
  if (kind === "chiller") {
    // Carrier AquaForce 30XV 500T air-cooled V-coil chiller (skid, V-coil bays, VFD cabinet, 16 top EC fans, red/blue nozzles)
    makePart(UNIT_BOX, "#334155", 0.65, 0.45, (s) => [0, s[1] * 0.06, 0], (s) => [s[0] * 1.01, s[1] * 0.12, s[2] * 1.01]);
    makePart(UNIT_BOX, arr.color || "#cbd5e1", 0.42, 0.35, (s) => [s[0] * 0.06, s[1] * 0.46, 0], (s) => [s[0] * 0.88, s[1] * 0.68, s[2] * 0.94]);
    makePart(UNIT_BOX, "#f8fafc", 0.36, 0.22, (s) => [-s[0] * 0.44, s[1] * 0.52, 0], (s) => [s[0] * 0.11, s[1] * 0.82, s[2] * 0.96]);
    makePart(UNIT_CYL_X, "#0284c7", 0.35, 0.45, (s) => [-s[0] * 0.50, s[1] * 0.22, s[2] * 0.22], (s) => [s[0] * 0.06, s[1] * 0.09, s[1] * 0.09]);
    makePart(UNIT_CYL_X, "#dc2626", 0.35, 0.45, (s) => [-s[0] * 0.50, s[1] * 0.22, -s[2] * 0.22], (s) => [s[0] * 0.06, s[1] * 0.09, s[1] * 0.09]);
    for (let fi = 0; fi < 8; fi++) {
      const fx = -0.32 + fi * 0.105;
      for (const fz of [-0.24, 0.24]) {
        makePart(UNIT_CYL, "#1e293b", 0.42, 0.48, (s) => [s[0] * fx, s[1] * 0.90, s[2] * fz], (s) => [s[2] * 0.38, s[1] * 0.18, s[2] * 0.38]);
      }
    }
  } else if (kind === "megapack") {
    // Tesla Megapack 2 XL (concrete plinth, white 4-bay doors, dark thermal roof, front seam ribs)
    makePart(UNIT_BOX, "#94a3b8", 0.85, 0.06, (s) => [0, s[1] * 0.04, 0], (s) => [s[0] * 1.04, s[1] * 0.08, s[2] * 1.06]);
    makePart(UNIT_BOX, arr.color || "#f8fafc", 0.34, 0.16, (s) => [0, s[1] * 0.47, 0], (s) => [s[0], s[1] * 0.78, s[2] * 0.96]);
    makePart(UNIT_BOX, arr.accent_color || "#1e293b", 0.58, 0.35, (s) => [0, s[1] * 0.93, 0], (s) => [s[0] * 0.94, s[1] * 0.14, s[2] * 0.88]);
    for (const sx of [-0.25, 0.0, 0.25]) {
      makePart(UNIT_BOX, "#334155", 0.55, 0.3, (s) => [s[0] * sx, s[1] * 0.47, s[2] * 0.485], (s) => [s[0] * 0.018, s[1] * 0.74, s[2] * 0.03]);
    }
  } else if (kind === "solar_turbine") {
    // Solar SMT-130 mobile gas turbine trailer (chassis, intake house, yellow turbine module, stack, gen, orange terminal box)
    makePart(UNIT_BOX, "#1e293b", 0.65, 0.42, (s) => [0, s[1] * 0.09, 0], (s) => [s[0], s[1] * 0.18, s[2] * 0.96]);
    makePart(UNIT_BOX, "#94a3b8", 0.48, 0.35, (s) => [-s[0] * 0.37, s[1] * 0.52, 0], (s) => [s[0] * 0.24, s[1] * 0.68, s[2] * 0.94]);
    makePart(UNIT_BOX, "#eab308", 0.40, 0.30, (s) => [-s[0] * 0.05, s[1] * 0.46, 0], (s) => [s[0] * 0.36, s[1] * 0.56, s[2] * 0.90]);
    makePart(UNIT_CYL, "#64748b", 0.38, 0.52, (s) => [-s[0] * 0.04, s[1] * 0.86, 0], (s) => [s[2] * 0.56, s[1] * 0.28, s[2] * 0.56]);
    makePart(UNIT_BOX, "#334155", 0.50, 0.36, (s) => [s[0] * 0.28, s[1] * 0.41, 0], (s) => [s[0] * 0.28, s[1] * 0.46, s[2] * 0.88]);
    makePart(UNIT_BOX, "#ea580c", 0.44, 0.25, (s) => [s[0] * 0.455, s[1] * 0.31, 0], (s) => [s[0] * 0.08, s[1] * 0.26, s[2] * 0.72]);
  } else if (kind === "cat_genset") {
    // CAT 3516E 3000kW containerized genset (black fuel base, yellow body, 4 black louvres, dual roof exhaust silencers)
    makePart(UNIT_BOX, "#111827", 0.70, 0.40, (s) => [0, s[1] * 0.08, 0], (s) => [s[0], s[1] * 0.16, s[2]]);
    makePart(UNIT_BOX, "#facc15", 0.38, 0.28, (s) => [0, s[1] * 0.49, 0], (s) => [s[0] * 0.98, s[1] * 0.66, s[2] * 0.96]);
    for (const lx of [-0.30, -0.10, 0.10, 0.30]) {
      makePart(UNIT_BOX, "#1e293b", 0.62, 0.35, (s) => [s[0] * lx, s[1] * 0.48, s[2] * 0.485], (s) => [s[0] * 0.13, s[1] * 0.46, s[2] * 0.04]);
    }
    makePart(UNIT_CYL_X, "#64748b", 0.35, 0.55, (s) => [-s[0] * 0.10, s[1] * 0.90, -s[2] * 0.18], (s) => [s[0] * 0.44, s[2] * 0.24, s[2] * 0.24]);
    makePart(UNIT_CYL_X, "#64748b", 0.35, 0.55, (s) => [-s[0] * 0.10, s[1] * 0.90, s[2] * 0.18], (s) => [s[0] * 0.44, s[2] * 0.24, s[2] * 0.24]);
  } else if (kind === "crah") {
    // Vertiv Liebert CW 300kW CRAH
    makePart(UNIT_BOX, "#334155", 0.50, 0.32, (s) => [0, s[1] * 0.42, 0], (s) => [s[0], s[1] * 0.84, s[2]]);
    makePart(UNIT_BOX, "#cbd5e1", 0.44, 0.30, (s) => [0, s[1] * 0.92, 0], (s) => [s[0] * 0.98, s[1] * 0.16, s[2] * 0.98]);
    makePart(UNIT_BOX, "#0284c7", 0.32, 0.22, (s) => [0, s[1] * 0.56, s[2] * 0.505], (s) => [s[0] * 0.16, s[1] * 0.18, s[2] * 0.04]);
    makePart(UNIT_CYL, "#dc2626", 0.38, 0.45, (s) => [s[0] * 0.34, s[1] * 0.22, s[2] * 0.51], (s) => [s[2] * 0.12, s[1] * 0.28, s[2] * 0.12]);
    makePart(UNIT_CYL, "#0284c7", 0.38, 0.45, (s) => [s[0] * 0.20, s[1] * 0.22, s[2] * 0.51], (s) => [s[2] * 0.12, s[1] * 0.28, s[2] * 0.12]);
  } else if (kind === "supermicro_h100_rack" || kind === "supermicro_h200_rack" || kind === "supermicro_b200_rack") {
    const trimHex = kind === "supermicro_b200_rack" ? "#f59e0b" : (kind === "supermicro_h200_rack" ? "#06b6d4" : "#3b82f6");
    makePart(UNIT_BOX, "#1e293b", 0.48, 0.30, (s) => [0, s[1] * 0.50, 0], (s) => [s[0], s[1], s[2]]);
    makePart(UNIT_BOX, "#0d9488", 0.36, 0.35, (s) => [0, s[1] * 0.11, s[2] * 0.505], (s) => [s[0] * 0.88, s[1] * 0.10, s[2] * 0.04]);
    makePart(UNIT_BOX, "#65a30d", 0.36, 0.35, (s) => [0, s[1] * 0.93, s[2] * 0.505], (s) => [s[0] * 0.88, s[1] * 0.06, s[2] * 0.04]);
    for (let ni = 0; ni < 4; ni++) {
      makePart(UNIT_BOX, trimHex, 0.34, 0.36, (s) => [0, s[1] * (0.26 + ni * 0.17), s[2] * 0.505], (s) => [s[0] * 0.86, s[1] * 0.11, s[2] * 0.03]);
    }
    makePart(UNIT_CYL, "#0284c7", 0.35, 0.45, (s) => [-s[0] * 0.24, s[1] * 0.50, -s[2] * 0.505], (s) => [s[0] * 0.14, s[1] * 0.90, s[0] * 0.14]);
    makePart(UNIT_CYL, "#dc2626", 0.35, 0.45, (s) => [s[0] * 0.24, s[1] * 0.50, -s[2] * 0.505], (s) => [s[0] * 0.14, s[1] * 0.90, s[0] * 0.14]);
  } else if (kind === "nvl72_rack") {
    makePart(UNIT_BOX, "#111827", 0.44, 0.32, (s) => [0, s[1] * 0.50, 0], (s) => [s[0], s[1], s[2]]);
    makePart(UNIT_BOX, "#76b900", 0.32, 0.38, (s) => [0, s[1] * 0.86, s[2] * 0.505], (s) => [s[0] * 0.88, s[1] * 0.11, s[2] * 0.04]);
    makePart(UNIT_BOX, "#76b900", 0.32, 0.38, (s) => [0, s[1] * 0.12, s[2] * 0.505], (s) => [s[0] * 0.88, s[1] * 0.12, s[2] * 0.04]);
    makePart(UNIT_CYL, "#0284c7", 0.35, 0.45, (s) => [-s[0] * 0.24, s[1] * 0.50, -s[2] * 0.505], (s) => [s[0] * 0.14, s[1] * 0.92, s[0] * 0.14]);
    makePart(UNIT_CYL, "#dc2626", 0.35, 0.45, (s) => [s[0] * 0.24, s[1] * 0.50, -s[2] * 0.505], (s) => [s[0] * 0.14, s[1] * 0.92, s[0] * 0.14]);
  } else if (kind === "switch_rack") {
    makePart(UNIT_BOX, "#1e293b", 0.50, 0.32, (s) => [0, s[1] * 0.50, 0], (s) => [s[0], s[1], s[2]]);
    for (let si = 0; si < 4; si++) {
      makePart(UNIT_BOX, "#76b900", 0.34, 0.40, (s) => [0, s[1] * (0.24 + si * 0.18), s[2] * 0.505], (s) => [s[0] * 0.88, s[1] * 0.07, s[2] * 0.04]);
    }
  } else if (kind === "cooling_cell") {
    makePart(UNIT_BOX, arr.color || "#475569", 0.55, 0.32, (s) => [0, s[1] * 0.44, 0], (s) => [s[0], s[1] * 0.86, s[2]]);
    makePart(UNIT_CYL, "#1e293b", 0.45, 0.45, (s) => [0, s[1] * 0.92, 0], (s) => [Math.min(s[0], s[2]) * 0.85, s[1] * 0.16, Math.min(s[0], s[2]) * 0.85]);
  } else if (kind === "rack") {
    makePart(UNIT_BOX, arr.color || "#1e3a5f", 0.48, 0.25, (s) => [0, s[1] * 0.50, 0], (s) => [s[0], s[1], s[2]]);
    makePart(UNIT_BOX, arr.accent_color || "#06b6d4", 0.35, 0.4, (s) => [0, s[1] * 0.50, s[2] * 0.46], (s) => [s[0] * 0.72, s[1] * 0.88, Math.max(0.06, s[2] * 0.12)]);
  } else if (kind === "legacy_rtu" || kind === "legacy_rack") {
    makePart(UNIT_BOX, arr.color || (kind === "legacy_rtu" ? "#94a3b8" : "#78716c"), 0.75, 0.18, (s) => [0, s[1] * 0.50, 0], (s) => s);
  } else {
    makePart(UNIT_BOX, arr.color || "#cbd5e1", 0.82, 0.08, (s) => [0, s[1] * 0.50, 0], (s) => s);
  }
  return { arr, items, parts };
});

function updateInstancedArrays(t) {
  const mat4 = new THREE.Matrix4();
  const posV = new THREE.Vector3();
  const quat = new THREE.Quaternion();
  const sclV = new THREE.Vector3();
  const zeroMat = new THREE.Matrix4().makeScale(0, 0, 0);
  const baseC = new THREE.Color();
  const curedC = new THREE.Color();
  const commStart = TRACE.commissioning_start_t ?? 9999;
  const inComm = t >= commStart;

  for (const actor of instancedArrayActors) {
    const arr = actor.arr;
    const action = arr.action || "static";
    const dropH = arr.drop_height ?? 18.0;
    const actT0 = arr.t_start ?? 0;

    if (arr.commission_glow && actor.parts.length > 0) {
      for (const pt of actor.parts) {
        if (inComm) {
          pt.mat.emissive.set(arr.glow_color || "#f59e0b");
          pt.mat.emissiveIntensity = 0.22 + 0.22 * Math.sin(t * 7.0);
        } else {
          pt.mat.emissive.set(0x000000);
          pt.mat.emissiveIntensity = 0;
        }
      }
    }

    if (action === "pour_rise" && actor.parts.length > 0 && arr.cured_color) {
      const avgP = clamp((t - actT0) / Math.max(0.2, (arr.t_end ?? actT0 + 1) - actT0), 0, 1);
      baseC.set(arr.color || "#475569");
      curedC.set(arr.cured_color);
      actor.parts[0].mat.color.lerpColors(baseC, curedC, clamp((avgP - 0.3) / 0.7, 0, 1));
    } else if (action === "demolish" && actor.parts.length > 0) {
      const actT1 = arr.t_end ?? actT0 + 1.5;
      const inDemo = t >= actT0 && t <= actT1;
      for (const pt of actor.parts) {
        if (inDemo) {
          pt.mat.emissive.set("#ef4444");
          pt.mat.emissiveIntensity = 0.42 + 0.32 * Math.sin(t * 14);
        } else {
          pt.mat.emissive.set(0x000000);
          pt.mat.emissiveIntensity = 0;
        }
      }
    }

    for (let i = 0; i < actor.items.length; i++) {
      const inst = actor.items[i];
      const t0 = inst.t_start ?? actT0;
      const t1 = inst.t_end ?? t0 + 0.5;
      if (action === "demolish") {
        if (t > t1) {
          for (const pt of actor.parts) pt.im.setMatrixAt(i, zeroMat);
          continue;
        }
      } else if (t < t0) {
        for (const pt of actor.parts) pt.im.setMatrixAt(i, zeroMat);
        continue;
      }
      const p = clamp((t - t0) / Math.max(0.01, t1 - t0), 0, 1);
      const baseP = toThree([inst.pos[0], inst.pos[1], inst.pos[2]]);
      const sz3 = sizeToThree(inst.size);
      const rotZ = inst.rot_z || 0;
      quat.setFromAxisAngle(new THREE.Vector3(0, 1, 0), rotZ);

      let zOffset = 0;
      let yScale = 1;
      if (action === "demolish") {
        yScale = t < t0 ? 1.0 : Math.max(0.04, 1.0 - 0.96 * easeInOutCubic(p));
      } else if (action === "hoist_drop") {
        zOffset = dropH * (1 - easeOutCubic(p));
      } else if (action === "pour_rise") {
        yScale = 0.06 + 0.94 * easeInOutCubic(p);
      }
      for (const pt of actor.parts) {
        const sc = pt.scaleFn(sz3);
        const of = pt.offFn(sz3);
        const offV = new THREE.Vector3(of[0], of[1] * yScale, of[2]).applyQuaternion(quat);
        posV.set(baseP.x + offV.x, baseP.y + offV.y + zOffset, baseP.z + offV.z);
        sclV.set(sc[0], sc[1] * yScale, sc[2]);
        mat4.compose(posV, quat, sclV);
        pt.im.setMatrixAt(i, mat4);
      }
    }
    for (const pt of actor.parts) pt.im.instanceMatrix.needsUpdate = true;
  }
}

// --- Animated Roof Cutaway Planes ---
function makeRoofTexture(labelText) {
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = 1024;
  const g = c.getContext("2d");
  g.fillStyle = "#f4f6f8";
  g.fillRect(0, 0, 512, 1024);
  g.strokeStyle = "rgba(100, 116, 139, 0.25)";
  g.lineWidth = 2;
  for (let y = 0; y <= 1024; y += 64) {
    g.beginPath();
    g.moveTo(0, y);
    g.lineTo(512, y);
    g.stroke();
  }
  for (let x = 0; x <= 512; x += 64) {
    g.beginPath();
    g.moveTo(x, 0);
    g.lineTo(x, 1024);
    g.stroke();
  }
  if (labelText) {
    g.save();
    g.translate(256, 512);
    g.rotate(-Math.PI / 2);
    g.fillStyle = "rgba(30, 72, 54, 0.80)";
    g.font = "900 84px Inter, Arial, sans-serif";
    g.textAlign = "center";
    g.textBaseline = "middle";
    g.fillText(labelText, 0, 0);
    g.restore();
  }
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

const roofActors = (TRACE.roof_cutaways || []).map((rc) => {
  const tex = makeRoofTexture(rc.label_text || "");
  const mat = new THREE.MeshStandardMaterial({
    map: tex,
    roughness: 0.72,
    metalness: 0.05,
    transparent: true,
    opacity: 0.96,
    side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(UNIT_BOX, mat);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  scene.add(mesh);
  return { rc, mat, mesh };
});

function updateRoofCutaways(t) {
  for (const ra of roofActors) {
    const rc = ra.rc;
    const kfs = rc.keyframes || [];
    if (kfs.length === 0) continue;
    let a = kfs[0];
    let b = kfs[0];
    let u = 0;
    if (t >= kfs[kfs.length - 1].t) {
      a = b = kfs[kfs.length - 1];
      u = 1;
    } else {
      for (let i = 0; i < kfs.length - 1; i++) {
        if (t >= kfs[i].t && t <= kfs[i + 1].t) {
          a = kfs[i];
          b = kfs[i + 1];
          u = easeInOutCubic((t - a.t) / Math.max(1e-5, b.t - a.t));
          break;
        }
      }
    }
    const op = lerp(a.opacity ?? 0.96, b.opacity ?? 0.96, u);
    const liftZ = lerp(a.lift_z ?? 0, b.lift_z ?? 0, u);
    ra.mesh.visible = op > 0.02;
    const baseP = toThree([rc.pos[0], rc.pos[1], rc.pos[2] + liftZ]);
    ra.mesh.position.copy(baseP);
    ra.mesh.scale.set(...sizeToThree(rc.size));
    ra.mat.opacity = op;
    ra.mat.transparent = op < 0.99;
    ra.mat.depthWrite = op >= 0.6;
  }
}

let composer = null;
try {
  if (renderer.capabilities && renderer.capabilities.isWebGL2 && WIDTH >= 960) {
    composer = new EffectComposer(renderer);
    composer.addPass(new RenderPass(scene, camera));
    const gtaoPass = new GTAOPass(scene, camera, WIDTH, HEIGHT);
    gtaoPass.output = GTAOPass.OUTPUT.Default;
    gtaoPass.updateGtaoMaterial({
      radius: Math.max(0.8, span * 0.012),
      distanceExponent: 1.5,
      thickness: 1.0,
      scale: 1.0,
      samples: 10,
      distanceFallOff: 1.0,
    });
    composer.addPass(gtaoPass);
    composer.addPass(new OutputPass());
  }
} catch {
  composer = null;
}

window.__TEXSYS_SET_TRACE_TIME = function(tSec) {
  updateCamera(tSec);
  updateMorphAndLinks(tSec);
  updateInstancedArrays(tSec);
  updateRoofCutaways(tSec);
  for (const pa of pipeActors) updatePipeActor(pa, tSec);
  updateExcavation(tSec);
  updateBatches(tSec);
  updateCrane(tSec);
  updateHud(tSec);
  camera.updateMatrixWorld();
  updateEvents(tSec);
  if (composer) {
    try {
      composer.render();
      return;
    } catch {
      composer = null;
    }
  }
  renderer.render(scene, camera);
};

groundTexPromise.then(() => {
  window.__TEXSYS_SET_TRACE_TIME(0);
  window.__TEXSYS_TRACE_READY = true;
});
</script>
</body>
</html>`;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (!opts.trace || !opts["frames-dir"]) {
    console.error("Usage: render_trace_headless.mjs --trace <json> --frames-dir <dir>");
    process.exit(2);
  }
  const trace = JSON.parse(fs.readFileSync(opts.trace, "utf8"));
  const width = Number(opts.width) || 1920;
  const height = Number(opts.height) || 1080;
  const fps = Math.max(1, Number(opts.fps) || Number(trace.fps) || 24);
  const durationSec = Math.max(0.25, Number(trace.duration_sec) || 14.0);
  const totalFrames = Math.max(2, Math.round(durationSec * fps));
  const snapTimes = (opts["snapshot-times"] || "")
    .split(",")
    .map((s) => Number(s.trim()))
    .filter((n) => Number.isFinite(n) && n >= 0);

  const html = buildTraceHtml(trace, { width, height });
  const server = http.createServer((req, res) => {
    const reqUrl = decodeURIComponent((req.url || "/").split("?")[0]);
    if (reqUrl === "/") {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end(html);
      return;
    }
    if (reqUrl === "/ground-texture" && trace.ground_texture && trace.ground_texture.path) {
      const gfile = path.resolve(String(trace.ground_texture.path));
      if (fs.existsSync(gfile)) {
        const ext = path.extname(gfile).toLowerCase();
        const ctype = ext === ".jpg" || ext === ".jpeg" ? "image/jpeg" : "image/png";
        res.writeHead(200, { "Content-Type": ctype });
        fs.createReadStream(gfile).pipe(res);
        return;
      }
    }
    if (reqUrl.startsWith("/three/")) {
      const rel = path.basename(reqUrl);
      const file = path.join(THREE_BUILD_DIR, rel);
      if (fs.existsSync(file)) {
        res.writeHead(200, { "Content-Type": "application/javascript; charset=utf-8" });
        fs.createReadStream(file).pipe(res);
        return;
      }
    }
    if (reqUrl.startsWith("/three-addons/")) {
      const rel = reqUrl.slice("/three-addons/".length);
      const file = path.resolve(THREE_JSM_DIR, rel);
      if (file.startsWith(THREE_JSM_DIR + path.sep) && fs.existsSync(file)) {
        res.writeHead(200, { "Content-Type": "application/javascript; charset=utf-8" });
        fs.createReadStream(file).pipe(res);
        return;
      }
    }
    res.writeHead(404).end();
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const port = server.address().port;

  const playwrightPkg = loadPlaywright();
  const executablePath = findChromiumExecutable(playwrightPkg);
  const launchOpts = {
    headless: true,
    args: [
      "--no-sandbox",
      "--use-gl=angle",
      "--use-angle=swiftshader",
      "--enable-unsafe-swiftshader",
      "--ignore-gpu-blocklist",
    ],
  };
  if (executablePath) launchOpts.executablePath = executablePath;

  const browser = await playwrightPkg.chromium.launch(launchOpts);
  try {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
    const errors = [];
    page.on("pageerror", (err) => errors.push(err.message));
    await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "load" });
    await page.waitForFunction(() => window.__TEXSYS_TRACE_READY === true, null, {
      timeout: 30000,
    });

    fs.mkdirSync(opts["frames-dir"], { recursive: true });
    for (let i = 0; i < totalFrames; i++) {
      const tSec = (i / Math.max(1, totalFrames - 1)) * durationSec;
      await page.evaluate((t) => window.__TEXSYS_SET_TRACE_TIME(t), tSec);
      const framePath = path.join(opts["frames-dir"], `frame_${String(i).padStart(4, "0")}.jpg`);
      await page.screenshot({ path: framePath, type: "jpeg", quality: 92 });
    }

    if (opts["snapshot-dir"] && snapTimes.length > 0) {
      fs.mkdirSync(opts["snapshot-dir"], { recursive: true });
      for (let k = 0; k < snapTimes.length; k++) {
        const st = snapTimes[k];
        await page.evaluate((t) => window.__TEXSYS_SET_TRACE_TIME(t), st);
        const snapPath = path.join(opts["snapshot-dir"], `snap_${k + 1}_${st.toFixed(1)}s.png`);
        await page.screenshot({ path: snapPath, type: "png" });
      }
    }

    if (errors.length > 0) {
      console.error("Trace renderer page warnings:", errors.join("; "));
    }
  } finally {
    await browser.close();
    server.close();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
