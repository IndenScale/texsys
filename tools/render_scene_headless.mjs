#!/usr/bin/env node
/**
 * Headless Three.js + Engineering HUD PNG renderer for texsys visual diagnostics.
 * Uses local node_modules/three and local Playwright Chromium (zero network).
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

function parseArgs(argv) {
  const out = {
    view: "composite",
    theme: "light",
    width: 1920,
    height: 1080,
    hud: "1",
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

function buildHtml(scene, opts) {
  const isDark = opts.theme === "dark";
  const showHud = opts.hud !== "0";
  const view = opts.view;
  const verdict = String(scene.verdict || "FAIL").toUpperCase();
  const kpis = scene.kpis || {};
  const delta = scene.before_delta;
  const violations = scene.violations || [];
  const bottlenecks = scene.top_bottlenecks || [];
  const dims = scene.dimensions || {};
  const dimLabels = {
    annual_energy_water: "8760h Energy / Water",
    ai_goodput: "AI Goodput",
    reliability_blast_radius: "Blast Radius",
    robustness_upgradeability: "Upgradeability",
    constructability_schedule: "Schedule NPV",
  };

  const verdictBg =
    verdict === "PASS" ? "#059669" : verdict === "INDETERMINATE" ? "#d97706" : "#dc2626";

  const hudHtml = showHud
    ? `
    <aside class="hud-panel">
      <div class="hud-header">
        <span class="badge" style="background:${verdictBg}">${escapeHtml(verdict)}</span>
        <div class="title-wrap">
          <div class="proj-title">${escapeHtml(scene.project_name || "texsys")}</div>
          <div class="proj-sub">${escapeHtml(scene.source_kind || "")} · mode=${escapeHtml(scene.mode || "full")}</div>
        </div>
      </div>

      <div class="kpi-grid">
        <div class="kpi"><div class="kv">${kpis.objects ?? 0}</div><div class="kl">OBJECTS</div></div>
        <div class="kpi"><div class="kv">${kpis.it_kw ?? 0} kW</div><div class="kl">IT LOAD</div></div>
        <div class="kpi"><div class="kv" style="color:${(kpis.violations ?? 0) > 0 ? "#dc2626" : "#059669"}">${kpis.violations ?? 0}</div><div class="kl">VIOLATIONS</div></div>
        <div class="kpi"><div class="kv">${Number(scene.score_100 ?? 0).toFixed(2)}</div><div class="kl">5D SCORE</div></div>
      </div>

      ${
        delta
          ? `<div class="delta-banner ${delta.after_verdict === "PASS" ? "delta-pass" : "delta-warn"}">
              <span>${escapeHtml(delta.before_verdict)} → ${escapeHtml(delta.after_verdict)}</span>
              <span>Violations ${delta.before_violations} → ${delta.after_violations}</span>
              <span>Score ${delta.before_score_100} → ${delta.after_score_100}</span>
            </div>`
          : ""
      }

      <div class="section-title">ENGINEERING DIAGNOSTICS &amp; BOTTLENECKS</div>
      <div class="diag-list">
        ${
          violations.length === 0
            ? `<div class="diag-item ok"><span class="dot ok"></span><span>All mandatory 3D BVH, physical network &amp; rule checks passed.</span></div>`
            : violations
                .slice(0, 5)
                .map(
                  (v) =>
                    `<div class="diag-item fail"><span class="dot fail"></span><span><strong>${escapeHtml(v.rule || "FAIL")}</strong> · ${escapeHtml(v.message || v.target || "")}</span></div>`,
                )
                .join("")
        }
        ${bottlenecks
          .slice(0, 4)
          .map((b) => {
            const st = String(b.status || "OK");
            const cls = st === "OK" ? "ok" : st === "FAIL" ? "fail" : "warn";
            const m = Number(b.margin_pct ?? 0);
            return `<div class="diag-item ${cls}"><span class="dot ${cls}"></span><span><code>${escapeHtml(b.constraint_id)}</code>: ${escapeHtml(b.observed)} ${escapeHtml(b.unit || "")} (limit ${escapeHtml(b.limit)}, margin ${m >= 0 ? "+" : ""}${m.toFixed(1)}%)</span></div>`;
          })
          .join("")}
      </div>

      ${
        Object.keys(dims).length > 0
          ? `<div class="section-title" style="margin-top:14px">5D VALUATION PROFILE</div>
             <div class="bars">
               ${Object.entries(dims)
                 .map(([k, d]) => {
                   const sc = Math.max(0, Math.min(100, Number(d.score_100 ?? 0)));
                   return `<div class="bar-row">
                     <div class="bar-label">${escapeHtml(dimLabels[k] || k)}</div>
                     <div class="bar-track"><div class="bar-fill" style="width:${sc.toFixed(1)}%"></div></div>
                     <div class="bar-val">${sc.toFixed(1)}</div>
                   </div>`;
                 })
                 .join("")}
             </div>`
          : ""
      }

      <div class="legend">
        <span><i style="background:#1e3a5f"></i>Rack</span>
        <span><i style="background:#0d9488"></i>CDU</span>
        <span><i style="background:#1d6fd6"></i>Fluid Pipe</span>
        <span><i style="background:#d97706"></i>Busway / Cable</span>
        <span><i style="background:#dc2626"></i>Violation / Clash</span>
      </div>

      <div class="hud-footer">TexSys Diagnostic Studio · Concept / Synthetic Benchmark · Not for Construction</div>
    </aside>`
    : "";

  const stepBanner = scene.step_label
    ? `<div class="step-banner">${escapeHtml(scene.step_label)}</div>`
    : "";

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: ${opts.width}px;
    height: ${opts.height}px;
    overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", "Segoe UI", sans-serif;
    background: ${isDark ? "#0b111a" : "#edf2f7"};
    color: ${isDark ? "#f8fafc" : "#0f172a"};
  }
  .root {
    position: relative;
    width: 100%;
    height: 100%;
    display: flex;
    padding: 20px;
    gap: 18px;
  }
  .step-banner {
    position: absolute;
    top: 20px;
    left: 20px;
    right: 20px;
    height: 40px;
    z-index: 30;
    background: ${isDark ? "rgba(15,23,42,0.92)" : "rgba(255,255,255,0.94)"};
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"};
    border-radius: 10px;
    display: flex;
    align-items: center;
    padding: 0 18px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 14px;
    font-weight: 700;
    box-shadow: 0 4px 16px rgba(15,23,42,0.08);
  }
  .has-step .hud-panel, .has-step .viewport-wrap {
    margin-top: 52px;
    height: calc(100% - 52px);
  }
  .hud-panel {
    width: 470px;
    flex-shrink: 0;
    height: 100%;
    background: ${isDark ? "rgba(17,24,39,0.94)" : "rgba(255,255,255,0.96)"};
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"};
    border-radius: 14px;
    padding: 20px;
    display: flex;
    flex-direction: column;
    box-shadow: 0 10px 30px rgba(15,23,42,0.08);
    z-index: 10;
  }
  .hud-header {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 14px;
  }
  .badge {
    padding: 5px 12px;
    border-radius: 7px;
    color: #fff;
    font-weight: 800;
    font-size: 12px;
    letter-spacing: 0.05em;
  }
  .proj-title {
    font-size: 17px;
    font-weight: 800;
    line-height: 1.2;
  }
  .proj-sub {
    font-size: 11px;
    color: ${isDark ? "#94a3b8" : "#64748b"};
    font-family: ui-monospace, SFMono-Regular, monospace;
    margin-top: 2px;
  }
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
    margin-bottom: 14px;
  }
  .kpi {
    background: ${isDark ? "#1e293b" : "#f8fafc"};
    border: 1px solid ${isDark ? "#334155" : "#e2e8f0"};
    border-radius: 9px;
    padding: 9px 10px;
  }
  .kv { font-size: 16px; font-weight: 800; }
  .kl { font-size: 9px; font-weight: 700; color: ${isDark ? "#94a3b8" : "#64748b"}; margin-top: 2px; letter-spacing: 0.04em; }
  .delta-banner {
    display: flex;
    justify-content: space-between;
    font-family: ui-monospace, SFMono-Regular, monospace;
    font-size: 11px;
    font-weight: 700;
    padding: 9px 12px;
    border-radius: 8px;
    margin-bottom: 14px;
  }
  .delta-pass { background: rgba(5,150,105,0.14); border: 1px solid #059669; }
  .delta-warn { background: rgba(217,119,6,0.14); border: 1px solid #d97706; }
  .section-title {
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.06em;
    color: ${isDark ? "#94a3b8" : "#475569"};
    margin-bottom: 8px;
  }
  .diag-list {
    display: flex;
    flex-direction: column;
    gap: 7px;
    overflow: hidden;
  }
  .diag-item {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    font-size: 11.5px;
    line-height: 1.38;
    padding: 7px 9px;
    border-radius: 7px;
    background: ${isDark ? "#172133" : "#f8fafc"};
    border-left: 3px solid transparent;
  }
  .diag-item.fail { border-left-color: #dc2626; background: ${isDark ? "rgba(220,38,38,0.12)" : "#fef2f2"}; }
  .diag-item.warn { border-left-color: #d97706; }
  .diag-item.ok { border-left-color: #059669; }
  .dot {
    width: 7px; height: 7px; border-radius: 50%; margin-top: 5px; flex-shrink: 0;
  }
  .dot.fail { background: #dc2626; }
  .dot.warn { background: #d97706; }
  .dot.ok { background: #059669; }
  .bars { display: flex; flex-direction: column; gap: 7px; }
  .bar-row { display: grid; grid-template-columns: 126px 1fr 42px; align-items: center; gap: 8px; font-size: 11px; }
  .bar-label { color: ${isDark ? "#cbd5e1" : "#475569"}; font-weight: 600; }
  .bar-track { height: 8px; border-radius: 4px; background: ${isDark ? "#1e293b" : "#e2e8f0"}; overflow: hidden; }
  .bar-fill { height: 100%; background: linear-gradient(90deg, #1d6fd6, #0d9488); border-radius: 4px; }
  .bar-val { font-family: ui-monospace, monospace; font-weight: 700; text-align: right; }
  .legend {
    margin-top: auto;
    padding-top: 12px;
    border-top: 1px solid ${isDark ? "#334155" : "#e2e8f0"};
    display: flex;
    flex-wrap: wrap;
    gap: 10px 14px;
    font-size: 11px;
    color: ${isDark ? "#cbd5e1" : "#475569"};
  }
  .legend span { display: inline-flex; align-items: center; gap: 5px; }
  .legend i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; }
  .hud-footer {
    margin-top: 10px;
    font-size: 10px;
    color: ${isDark ? "#64748b" : "#94a3b8"};
  }
  .viewport-wrap {
    position: relative;
    flex: 1;
    height: 100%;
    border-radius: 14px;
    overflow: hidden;
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"};
    background: ${isDark ? "#0f172a" : "#f4f7fa"};
  }
  canvas { display: block; width: 100%; height: 100%; }
  .view-tag {
    position: absolute;
    top: 14px;
    left: 16px;
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.06em;
    padding: 5px 10px;
    border-radius: 6px;
    background: ${isDark ? "rgba(15,23,42,0.84)" : "rgba(255,255,255,0.88)"};
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"};
    z-index: 15;
  }
  .inset-tag {
    position: absolute;
    right: 16px;
    bottom: 296px;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 0.05em;
    padding: 4px 8px;
    border-radius: 5px;
    background: ${isDark ? "rgba(15,23,42,0.88)" : "rgba(255,255,255,0.9)"};
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"};
    z-index: 15;
  }
  .callout {
    position: absolute;
    transform: translate(-50%, -120%);
    padding: 3px 8px;
    border-radius: 5px;
    font-family: ui-monospace, SFMono-Regular, monospace;
    font-size: 11px;
    font-weight: 800;
    color: #fff;
    background: #dc2626;
    box-shadow: 0 3px 10px rgba(220,38,38,0.38);
    white-space: nowrap;
    pointer-events: none;
    z-index: 18;
  }
  .callout-warn { background: #d97706; }
  .obj-label {
    position: absolute;
    transform: translate(-50%, -50%);
    font-family: ui-monospace, SFMono-Regular, monospace;
    font-size: 10px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 3px;
    background: ${isDark ? "rgba(15,23,42,0.75)" : "rgba(255,255,255,0.78)"};
    color: ${isDark ? "#e2e8f0" : "#0f172a"};
    pointer-events: none;
    z-index: 12;
  }
</style>
</head>
<body>
  <div class="root ${scene.step_label ? "has-step" : ""}">
    ${stepBanner}
    ${hudHtml}
    <div class="viewport-wrap" id="viewport-wrap">
      <div class="view-tag">3D DIAGNOSTIC VIEW · ${escapeHtml(view.toUpperCase())}</div>
      ${view === "composite" ? `<div class="inset-tag">PLAN TOP VIEW</div>` : ""}
      <canvas id="scene-canvas"></canvas>
    </div>
  </div>

<script type="module">
import * as THREE from "/three/three.module.js";

const SCENE_DATA = ${JSON.stringify(scene)};
const VIEW = ${JSON.stringify(view)};
const IS_DARK = ${JSON.stringify(isDark)};

const wrap = document.getElementById("viewport-wrap");
const canvas = document.getElementById("scene-canvas");
const W = wrap.clientWidth;
const H = wrap.clientHeight;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(1);
renderer.setSize(W, H, false);
renderer.setScissorTest(true);

const threeScene = new THREE.Scene();
threeScene.background = new THREE.Color(IS_DARK ? 0x0f172a : 0xf4f7fa);

const hemi = new THREE.HemisphereLight(0xffffff, IS_DARK ? 0x334155 : 0x94a3b8, 1.55);
threeScene.add(hemi);
const dir1 = new THREE.DirectionalLight(0xffffff, 1.45);
dir1.position.set(24, -18, 36);
threeScene.add(dir1);
const dir2 = new THREE.DirectionalLight(0xdbeafe, 0.55);
dir2.position.set(-18, 22, 16);
threeScene.add(dir2);

const bmin = SCENE_DATA.bounds_min;
const bmax = SCENE_DATA.bounds_max;
const cx = (bmin[0] + bmax[0]) * 0.5;
const cy = (bmin[1] + bmax[1]) * 0.5;
const cz = (bmin[2] + bmax[2]) * 0.5;
const offset = new THREE.Vector3(cx, cy, cz);
const span = Math.max(5, Math.hypot(bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2]));

// Subtle architectural grid
const grid = new THREE.GridHelper(Math.ceil(span * 1.8), 24, IS_DARK ? 0x334155 : 0x94a3b8, IS_DARK ? 0x1e293b : 0xdbe3ec);
grid.rotation.x = Math.PI / 2;
grid.position.set(0, 0, bmin[2] - cz - 0.01);
threeScene.add(grid);

// Architectural wireframe shell
if (SCENE_DATA.shell) {
  const so = SCENE_DATA.shell.origin_m;
  const ss = SCENE_DATA.shell.size_m;
  const shellGeo = new THREE.BoxGeometry(ss[0], ss[1], ss[2]);
  const shellMat = new THREE.MeshLambertMaterial({
    color: IS_DARK ? 0x334155 : 0xcbd5e1,
    transparent: true,
    opacity: 0.08,
    depthWrite: false,
    side: THREE.DoubleSide,
  });
  const shellMesh = new THREE.Mesh(shellGeo, shellMat);
  shellMesh.position.set(so[0] + ss[0] * 0.5 - cx, so[1] + ss[1] * 0.5 - cy, so[2] + ss[2] * 0.5 - cz);
  threeScene.add(shellMesh);
  const shellEdges = new THREE.LineSegments(
    new THREE.EdgesGeometry(shellGeo),
    new THREE.LineBasicMaterial({ color: IS_DARK ? 0x475569 : 0x94a3b8, transparent: true, opacity: 0.55 }),
  );
  shellEdges.position.copy(shellMesh.position);
  threeScene.add(shellEdges);
}

function colorForObject(obj) {
  if (obj.status === "violation") return 0xdc2626;
  if (obj.status === "warning") return 0xd97706;
  const cat = String(obj.category || "").toLowerCase();
  const disc = String(obj.discipline || "").toLowerCase();
  if (cat === "column" || disc === "structure") return 0x64748b;
  if (cat === "cdu") return 0x0d9488;
  if (cat === "chiller") return 0x2563eb;
  if (cat === "ups") return 0x4f46e5;
  if (cat === "pipe") return 0x1d6fd6;
  if (cat === "busway") return 0xd97706;
  if (cat === "cable") return 0x0284c7;
  if (cat === "service_envelope") return 0x06b6d4;
  if (cat === "door_swing") return 0x0891b2;
  return 0x1e3a5f;
}

const labelTargets = [];

for (const obj of SCENE_DATA.objects || []) {
  const col = colorForObject(obj);
  const ghost = Boolean(obj.ghost) && obj.status !== "violation";
  const isAlert = obj.status === "violation";
  const mat = new THREE.MeshLambertMaterial({
    color: col,
    emissive: isAlert ? 0x7f1d1d : 0x000000,
    emissiveIntensity: isAlert ? 0.55 : 0,
    transparent: ghost,
    opacity: ghost ? 0.22 : 0.94,
    depthWrite: !ghost,
    side: THREE.DoubleSide,
  });

  if (obj.kind === "box") {
    const [ox, oy, oz] = obj.origin_m;
    const [sx, sy, sz] = obj.size_m;
    const geo = new THREE.BoxGeometry(sx, sy, sz);
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.set(ox + sx * 0.5 - cx, oy + sy * 0.5 - cy, oz + sz * 0.5 - cz);
    threeScene.add(mesh);
    const edges = new THREE.LineSegments(
      new THREE.EdgesGeometry(geo),
      new THREE.LineBasicMaterial({
        color: isAlert ? 0xff4d4f : (IS_DARK ? 0x94a3b8 : 0x334155),
        transparent: true,
        opacity: isAlert ? 0.98 : ghost ? 0.45 : 0.55,
      }),
    );
    edges.position.copy(mesh.position);
    threeScene.add(edges);
    if (!ghost || isAlert) {
      labelTargets.push({
        id: obj.id,
        pos: new THREE.Vector3(ox + sx * 0.5 - cx, oy + sy * 0.5 - cy, oz + sz + 0.15 - cz),
      });
    }
  } else if (obj.kind === "cylinder") {
    const p0 = new THREE.Vector3(...obj.p0_m).sub(offset);
    const p1 = new THREE.Vector3(...obj.p1_m).sub(offset);
    const diff = p1.clone().sub(p0);
    const len = Math.max(0.05, diff.length());
    const geo = new THREE.CylinderGeometry(obj.radius_m, obj.radius_m, len, 20);
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.copy(p0).add(p1).multiplyScalar(0.5);
    mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), diff.normalize());
    threeScene.add(mesh);
  } else if (obj.kind === "prism" && Array.isArray(obj.points_2d) && obj.points_2d.length >= 3) {
    const shape = new THREE.Shape();
    obj.points_2d.forEach(([px, py], idx) => {
      if (idx === 0) shape.moveTo(px - cx, py - cy);
      else shape.lineTo(px - cx, py - cy);
    });
    shape.closePath();
    const geo = new THREE.ExtrudeGeometry(shape, { depth: obj.height_m || 0.05, bevelEnabled: false });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.z = (obj.z_m || 0.03) - cz;
    threeScene.add(mesh);
  } else if (obj.kind === "polyline" && Array.isArray(obj.points_m) && obj.points_m.length >= 2) {
    const curve = new THREE.CatmullRomCurve3(obj.points_m.map((p) => new THREE.Vector3(...p).sub(offset)));
    const geo = new THREE.TubeGeometry(curve, 36, obj.radius_m || 0.05, 12, false);
    threeScene.add(new THREE.Mesh(geo, mat));
  } else if (obj.kind === "mesh" && Array.isArray(obj.points) && Array.isArray(obj.faces)) {
    const positions = new Float32Array(obj.points.length * 3);
    obj.points.forEach((p, idx) => {
      positions[idx * 3] = p[0] - cx;
      positions[idx * 3 + 1] = p[1] - cy;
      positions[idx * 3 + 2] = p[2] - cz;
    });
    const indices = [];
    for (const face of obj.faces) {
      for (let k = 1; k < face.length - 1; k++) indices.push(face[0], face[k], face[k + 1]);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geo.setIndex(indices);
    geo.computeVertexNormals();
    threeScene.add(new THREE.Mesh(geo, mat));
  }
}

// 3D clash markers & violation spheres
for (const m of SCENE_DATA.markers || []) {
  const at = new THREE.Vector3(...m.at).sub(offset);
  const sphere = new THREE.Mesh(
    new THREE.SphereGeometry(Math.max(0.18, span * 0.014), 16, 16),
    new THREE.MeshBasicMaterial({ color: 0xdc2626 }),
  );
  sphere.position.copy(at);
  threeScene.add(sphere);
  if (m.kind === "clash_pair" && m.from && m.to) {
    const lineGeo = new THREE.BufferGeometry().setFromPoints([
      new THREE.Vector3(...m.from).sub(offset),
      new THREE.Vector3(...m.to).sub(offset),
    ]);
    threeScene.add(new THREE.Line(lineGeo, new THREE.LineBasicMaterial({ color: 0xdc2626 })));
  }
}

function makeCamera(viewKind, vw, vh) {
  const aspect = vw / Math.max(1, vh);
  if (viewKind === "top" || viewKind === "front") {
    const halfH = span * 0.56;
    const cam = new THREE.OrthographicCamera(-halfH * aspect, halfH * aspect, halfH, -halfH, 0.1, 2000);
    cam.up.set(0, 0, 1);
    if (viewKind === "top") {
      cam.up.set(0, 1, 0);
      cam.position.set(0, -0.001, span * 1.4);
    } else {
      cam.position.set(0, -span * 1.4, 0);
    }
    cam.lookAt(0, 0, 0);
    return cam;
  }
  const cam = new THREE.PerspectiveCamera(42, aspect, 0.1, 2000);
  cam.up.set(0, 0, 1);
  if (viewKind === "closeup" && (SCENE_DATA.markers || []).length > 0) {
    const target = new THREE.Vector3(...SCENE_DATA.markers[0].at).sub(offset);
    cam.position.copy(target).add(new THREE.Vector3(span * 0.42, -span * 0.52, span * 0.38));
    cam.lookAt(target);
  } else {
    cam.position.set(span * 0.90, -span * 1.12, span * 0.78);
    cam.lookAt(0, 0, 0);
  }
  return cam;
}

const mainViewKind = VIEW === "composite" ? "iso" : VIEW;
const mainCam = makeCamera(mainViewKind, W, H);
renderer.setViewport(0, 0, W, H);
renderer.setScissor(0, 0, W, H);
renderer.render(threeScene, mainCam);

if (VIEW === "composite") {
  const iw = Math.round(Math.min(380, W * 0.28));
  const ih = Math.round(Math.min(270, H * 0.27));
  const ix = W - iw - 14;
  const iy = 14;
  const insetCam = makeCamera("top", iw, ih);
  renderer.setViewport(ix, iy, iw, ih);
  renderer.setScissor(ix, iy, iw, ih);
  renderer.setClearColor(IS_DARK ? 0x111827 : 0xffffff, 1);
  renderer.clear();
  renderer.render(threeScene, insetCam);
  const frame = document.createElement("div");
  frame.style.position = "absolute";
  frame.style.right = "14px";
  frame.style.bottom = "14px";
  frame.style.width = iw + "px";
  frame.style.height = ih + "px";
  frame.style.border = "1.5px solid " + (IS_DARK ? "#475569" : "#94a3b8");
  frame.style.borderRadius = "8px";
  frame.style.pointerEvents = "none";
  frame.style.zIndex = "14";
  wrap.appendChild(frame);
}

// Project 2D HTML badges & object IDs cleanly onto main camera
mainCam.updateMatrixWorld();
for (const lt of labelTargets.slice(0, 20)) {
  const p = lt.pos.clone().project(mainCam);
  if (p.z >= -1 && p.z <= 1) {
    const el = document.createElement("div");
    el.className = "obj-label";
    el.textContent = lt.id;
    el.style.left = ((p.x * 0.5 + 0.5) * W).toFixed(1) + "px";
    el.style.top = ((-p.y * 0.5 + 0.5) * H).toFixed(1) + "px";
    wrap.appendChild(el);
  }
}

for (const m of (SCENE_DATA.markers || []).slice(0, 6)) {
  const p = new THREE.Vector3(...m.at).sub(offset).project(mainCam);
  if (p.z >= -1 && p.z <= 1) {
    const el = document.createElement("div");
    el.className = "callout" + (m.severity === "warning" ? " callout-warn" : "");
    el.textContent = m.label || "VIOLATION";
    el.style.left = ((p.x * 0.5 + 0.5) * W).toFixed(1) + "px";
    el.style.top = ((-p.y * 0.5 + 0.5) * H).toFixed(1) + "px";
    wrap.appendChild(el);
  }
}

window.__TEXSYS_RENDER_DONE = true;
</script>
</body>
</html>`;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (!opts.scene || !opts.output) {
    console.error("Usage: render_scene_headless.mjs --scene <json> --output <png>");
    process.exit(2);
  }
  const width = Number(opts.width) || 1920;
  const height = Number(opts.height) || 1080;
  const scene = JSON.parse(fs.readFileSync(opts.scene, "utf8"));
  const html = buildHtml(scene, { ...opts, width, height });

  const server = http.createServer((req, res) => {
    const reqUrl = (req.url || "/").split("?")[0];
    if (reqUrl === "/") {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end(html);
      return;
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
    await page.waitForFunction(() => window.__TEXSYS_RENDER_DONE === true, null, { timeout: 20000 });
    await page.waitForTimeout(150);
    await page.screenshot({ path: opts.output, type: "png" });
    if (errors.length > 0) {
      console.error("Renderer page warnings:", errors.join("; "));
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
