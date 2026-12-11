#!/usr/bin/env node
/**
 * Headless Three.js PBR + Architectural/Engineering HUD PNG & 30fps MP4 renderer.
 * Uses local node_modules/three (+ examples/jsm) and local Playwright Chromium (zero network).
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
    view: "composite",
    theme: "light",
    style: "diagnostic",
    width: 1920,
    height: 1080,
    hud: "1",
    animate: "0",
    frames: "360",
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

function buildDiagnosticHudHtml(scene, opts) {
  if (opts.hud === "0") return "";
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

  return `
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
        <div class="kpi"><div class="kv">${kpis.it_kw ? kpis.it_kw + " kW" : (kpis.mep_elements ?? 0)}</div><div class="kl">${kpis.it_kw ? "IT LOAD" : "MEP PRIMS"}</div></div>
        <div class="kpi"><div class="kv" style="color:${(kpis.violations ?? 0) > 0 ? "#dc2626" : "#059669"}">${kpis.violations ?? 0}</div><div class="kl">VIOLATIONS</div></div>
        <div class="kpi"><div class="kv">${Number(scene.score_100 ?? 0).toFixed(2)}</div><div class="kl">SCORE</div></div>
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
        <span><i style="background:#1e3a5f"></i>IT / Plant</span>
        <span><i style="background:#0284c7"></i>Liquid Cooling</span>
        <span><i style="background:#10b981"></i>Air / HVAC</span>
        <span><i style="background:#d97706"></i>Power / Busway</span>
        <span><i style="background:#dc2626"></i>Fire / Alert</span>
      </div>

      <div class="hud-footer">TexSys Diagnostic Studio · Concept / Reference Benchmark · Not for Construction</div>
    </aside>`;
}

function buildShowcaseHudHtml(scene, opts) {
  const kpis = scene.kpis || {};
  const layers = scene.layer_summary || [];
  const verdict = String(scene.verdict || "PASS").toUpperCase();
  const isPass = verdict === "PASS";
  const headline = isPass ? "ALL SYSTEMS. COORDINATED." : "AUDIT FINDINGS DETECTED.";
  const objTotal = Number(kpis.objects ?? 0).toLocaleString("en-US");
  const mepTotal = Number(kpis.mep_elements ?? kpis.objects ?? 0).toLocaleString("en-US");
  const layerTotal = layers.length || 7;
  const clashes = Number(kpis.hard_clashes ?? 0) + Number(kpis.violations ?? 0);

  const cardHtml =
    opts.hud === "0"
      ? ""
      : `
    <div class="showcase-card" id="showcase-card" style="${opts.animate === "1" ? "opacity:0;transform:translateY(12px);" : ""}">
      <div class="sc-eyebrow">
        <span class="sc-pill ${isPass ? "ok" : "fail"}">${escapeHtml(verdict)}</span>
        <span>${escapeHtml(scene.project_name || "texsys")}</span>
        ${scene.scene_file ? `<span class="sc-file">${escapeHtml(path.basename(scene.scene_file))}</span>` : ""}
      </div>
      <h1 class="sc-title">${escapeHtml(headline)}</h1>
      <div class="sc-sub">Full-discipline OpenUSD spatial &amp; MEP coordination · GB 50174 / OCP</div>

      <div class="sc-kpis">
        <div><div class="sc-kv">${escapeHtml(objTotal)}</div><div class="sc-kl">3D PRIMITIVES</div></div>
        <div><div class="sc-kv">${escapeHtml(mepTotal)}</div><div class="sc-kl">MEP ELEMENTS</div></div>
        <div><div class="sc-kv">${layerTotal}</div><div class="sc-kl">DISCIPLINES</div></div>
        <div><div class="sc-kv" style="color:${clashes === 0 ? "#059669" : "#dc2626"}">${clashes}</div><div class="sc-kl">HARD CLASHES</div></div>
      </div>

      <div class="sc-divider">DISCIPLINE LAYER BREAKDOWN · 3D CLASH AUDIT</div>
      <div class="sc-checklist">
        ${layers
          .map(
            (ls) => `
          <div class="sc-row">
            <span class="sc-dot" style="background:${escapeHtml(ls.color)}"></span>
            <span class="sc-name">${escapeHtml(ls.label)}</span>
            <span class="sc-count">${Number(ls.count).toLocaleString("en-US")}</span>
            <span class="sc-chk">✓</span>
          </div>`,
          )
          .join("")}
      </div>
      <div class="sc-footer">Reference model rendered by TexSys OpenUSD PBR · Concept level, not for construction</div>
    </div>`;

  const legendHtml = `
    <div class="sc-legend" id="sc-legend">
      ${layers
        .map(
          (ls) =>
            `<span><i style="background:${escapeHtml(ls.color)}"></i>${escapeHtml(ls.label.split("(")[0].trim())}</span>`,
        )
        .join("")}
    </div>`;

  const animPillHtml =
    opts.animate === "1" ? `<div class="anim-pill" id="anim-pill">INITIALIZING SCENE…</div>` : "";

  return cardHtml + legendHtml + animPillHtml;
}

function buildHtml(scene, opts) {
  const isDark = opts.theme === "dark";
  const isShowcase = opts.style === "showcase";
  const view = opts.view;

  const stepBanner =
    scene.step_label && !isShowcase
      ? `<div class="step-banner">${escapeHtml(scene.step_label)}</div>`
      : "";

  return `<!doctype html>
<html lang="en">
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
    width: ${opts.width}px;
    height: ${opts.height}px;
    overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", "Segoe UI", sans-serif;
    background: ${
      isDark
        ? "radial-gradient(circle at 65% 45%, #162235 0%, #090e17 75%)"
        : "radial-gradient(circle at 65% 42%, #ffffff 0%, #eaf0f6 78%)"
    };
    color: ${isDark ? "#f8fafc" : "#0f172a"};
  }
  .root {
    position: relative;
    width: 100%;
    height: 100%;
    display: flex;
    padding: ${isShowcase ? "0" : "20px"};
    gap: ${isShowcase ? "0" : "18px"};
  }
  .step-banner {
    position: absolute;
    top: 20px; left: 20px; right: 20px; height: 40px; z-index: 30;
    background: ${isDark ? "rgba(15,23,42,0.92)" : "rgba(255,255,255,0.94)"};
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"};
    border-radius: 10px;
    display: flex; align-items: center; padding: 0 18px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 14px; font-weight: 700;
  }
  .has-step .hud-panel, .has-step .viewport-wrap {
    margin-top: 52px;
    height: calc(100% - 52px);
  }
  .hud-panel {
    width: 470px; flex-shrink: 0; height: 100%;
    background: ${isDark ? "rgba(17,24,39,0.94)" : "rgba(255,255,255,0.96)"};
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"};
    border-radius: 14px; padding: 20px;
    display: flex; flex-direction: column;
    box-shadow: 0 10px 30px rgba(15,23,42,0.08); z-index: 10;
  }
  .hud-header { display: flex; align-items: center; gap: 12px; margin-bottom: 14px; }
  .badge { padding: 5px 12px; border-radius: 7px; color: #fff; font-weight: 800; font-size: 12px; letter-spacing: 0.05em; }
  .proj-title { font-size: 17px; font-weight: 800; line-height: 1.2; }
  .proj-sub { font-size: 11px; color: ${isDark ? "#94a3b8" : "#64748b"}; font-family: ui-monospace, monospace; margin-top: 2px; }
  .kpi-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 14px; }
  .kpi { background: ${isDark ? "#1e293b" : "#f8fafc"}; border: 1px solid ${isDark ? "#334155" : "#e2e8f0"}; border-radius: 9px; padding: 9px 10px; }
  .kv { font-size: 16px; font-weight: 800; }
  .kl { font-size: 9px; font-weight: 700; color: ${isDark ? "#94a3b8" : "#64748b"}; margin-top: 2px; letter-spacing: 0.04em; }
  .delta-banner { display: flex; justify-content: space-between; font-family: ui-monospace, monospace; font-size: 11px; font-weight: 700; padding: 9px 12px; border-radius: 8px; margin-bottom: 14px; }
  .delta-pass { background: rgba(5,150,105,0.14); border: 1px solid #059669; }
  .delta-warn { background: rgba(217,119,6,0.14); border: 1px solid #d97706; }
  .section-title { font-size: 11px; font-weight: 800; letter-spacing: 0.06em; color: ${isDark ? "#94a3b8" : "#475569"}; margin-bottom: 8px; }
  .diag-list { display: flex; flex-direction: column; gap: 7px; overflow: hidden; }
  .diag-item { display: flex; align-items: flex-start; gap: 8px; font-size: 11.5px; line-height: 1.38; padding: 7px 9px; border-radius: 7px; background: ${isDark ? "#172133" : "#f8fafc"}; border-left: 3px solid transparent; }
  .diag-item.fail { border-left-color: #dc2626; background: ${isDark ? "rgba(220,38,38,0.12)" : "#fef2f2"}; }
  .diag-item.warn { border-left-color: #d97706; }
  .diag-item.ok { border-left-color: #059669; }
  .dot { width: 7px; height: 7px; border-radius: 50%; margin-top: 5px; flex-shrink: 0; }
  .dot.fail { background: #dc2626; } .dot.warn { background: #d97706; } .dot.ok { background: #059669; }
  .bars { display: flex; flex-direction: column; gap: 7px; }
  .bar-row { display: grid; grid-template-columns: 126px 1fr 42px; align-items: center; gap: 8px; font-size: 11px; }
  .bar-label { color: ${isDark ? "#cbd5e1" : "#475569"}; font-weight: 600; }
  .bar-track { height: 8px; border-radius: 4px; background: ${isDark ? "#1e293b" : "#e2e8f0"}; overflow: hidden; }
  .bar-fill { height: 100%; background: linear-gradient(90deg, #1d6fd6, #0d9488); border-radius: 4px; }
  .bar-val { font-family: ui-monospace, monospace; font-weight: 700; text-align: right; }
  .legend { margin-top: auto; padding-top: 12px; border-top: 1px solid ${isDark ? "#334155" : "#e2e8f0"}; display: flex; flex-wrap: wrap; gap: 10px 14px; font-size: 11px; color: ${isDark ? "#cbd5e1" : "#475569"}; }
  .legend span { display: inline-flex; align-items: center; gap: 5px; }
  .legend i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; }
  .hud-footer { margin-top: 10px; font-size: 10px; color: ${isDark ? "#64748b" : "#94a3b8"}; }

  .viewport-wrap {
    position: relative;
    flex: 1;
    height: 100%;
    border-radius: ${isShowcase ? "0" : "14px"};
    overflow: hidden;
    border: ${isShowcase ? "none" : `1px solid ${isDark ? "#334155" : "#cbd5e1"}`};
  }
  canvas { display: block; width: 100%; height: 100%; }

  /* Showcase Floating Swiss Audit Card (matching editorial MEP aesthetic) */
  .showcase-card {
    position: absolute;
    top: 32px;
    left: 32px;
    width: 472px;
    padding: 26px 26px 20px;
    border-radius: 16px;
    background: ${isDark ? "rgba(15, 23, 42, 0.86)" : "rgba(255, 255, 255, 0.90)"};
    backdrop-filter: blur(18px);
    -webkit-backdrop-filter: blur(18px);
    border: 1px solid ${isDark ? "rgba(148,163,184,0.22)" : "rgba(15,23,42,0.10)"};
    box-shadow: 0 24px 60px rgba(15, 23, 42, 0.16);
    z-index: 25;
  }
  .sc-eyebrow {
    display: flex; align-items: center; gap: 8px;
    font-size: 11px; font-weight: 700; letter-spacing: 0.04em;
    color: ${isDark ? "#cbd5e1" : "#475569"}; margin-bottom: 10px;
  }
  .sc-pill {
    padding: 2px 8px; border-radius: 4px; font-size: 10px; font-weight: 800; color: #fff;
  }
  .sc-pill.ok { background: #059669; } .sc-pill.fail { background: #dc2626; }
  .sc-file { margin-left: auto; font-family: ui-monospace, monospace; font-size: 10px; opacity: 0.75; }
  .sc-title {
    font-size: 27px; font-weight: 900; letter-spacing: -0.02em; line-height: 1.1;
    color: ${isDark ? "#ffffff" : "#0b1320"};
  }
  .sc-sub {
    margin-top: 6px; font-size: 12px; color: ${isDark ? "#94a3b8" : "#64748b"};
  }
  .sc-kpis {
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px;
    margin-top: 20px; padding-bottom: 16px;
    border-bottom: 1px solid ${isDark ? "rgba(148,163,184,0.18)" : "rgba(15,23,42,0.08)"};
  }
  .sc-kv { font-size: 28px; font-weight: 800; letter-spacing: -0.02em; line-height: 1.05; }
  .sc-kl { font-size: 9.5px; font-weight: 700; letter-spacing: 0.05em; color: ${isDark ? "#94a3b8" : "#64748b"}; margin-top: 4px; }
  .sc-divider {
    margin-top: 14px; margin-bottom: 10px;
    font-size: 10.5px; font-weight: 800; letter-spacing: 0.06em; color: #059669;
  }
  .sc-checklist { display: flex; flex-direction: column; gap: 7px; }
  .sc-row {
    display: flex; align-items: center; gap: 9px;
    font-size: 12.5px; font-weight: 600;
    color: ${isDark ? "#e2e8f0" : "#1e293b"};
  }
  .sc-dot { width: 9px; height: 9px; border-radius: 3px; flex-shrink: 0; }
  .sc-name { flex: 1; }
  .sc-count { font-family: ui-monospace, monospace; font-size: 11.5px; color: ${isDark ? "#94a3b8" : "#64748b"}; }
  .sc-chk { color: #059669; font-weight: 900; font-size: 12px; }
  .sc-footer {
    margin-top: 16px; padding-top: 10px;
    border-top: 1px solid ${isDark ? "rgba(148,163,184,0.18)" : "rgba(15,23,42,0.08)"};
    font-size: 10px; font-style: italic; color: ${isDark ? "#64748b" : "#94a3b8"};
  }
  .sc-legend {
    position: absolute;
    right: 28px;
    bottom: 24px;
    display: flex;
    flex-wrap: wrap;
    gap: 8px 14px;
    padding: 9px 15px;
    border-radius: 999px;
    background: ${isDark ? "rgba(15, 23, 42, 0.78)" : "rgba(255, 255, 255, 0.84)"};
    backdrop-filter: blur(12px);
    border: 1px solid ${isDark ? "rgba(148,163,184,0.22)" : "rgba(15,23,42,0.08)"};
    font-size: 11px;
    font-weight: 600;
    color: ${isDark ? "#e2e8f0" : "#334155"};
    z-index: 20;
  }
  .sc-legend span { display: inline-flex; align-items: center; gap: 6px; }
  .sc-legend i { width: 9px; height: 9px; border-radius: 2px; display: inline-block; }
  .anim-pill {
    position: absolute;
    left: 32px;
    bottom: 24px;
    padding: 8px 16px;
    border-radius: 8px;
    background: ${isDark ? "rgba(15,23,42,0.88)" : "rgba(15,23,42,0.85)"};
    color: #f8fafc;
    font-family: ui-monospace, SFMono-Regular, monospace;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.04em;
    z-index: 26;
  }

  .view-tag {
    position: absolute; top: 14px; left: 16px;
    font-size: 11px; font-weight: 800; letter-spacing: 0.06em; padding: 5px 10px; border-radius: 6px;
    background: ${isDark ? "rgba(15,23,42,0.84)" : "rgba(255,255,255,0.88)"};
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"}; z-index: 15;
  }
  .inset-tag {
    position: absolute; right: 16px; bottom: 296px;
    font-size: 10px; font-weight: 800; letter-spacing: 0.05em; padding: 4px 8px; border-radius: 5px;
    background: ${isDark ? "rgba(15,23,42,0.88)" : "rgba(255,255,255,0.9)"};
    border: 1px solid ${isDark ? "#334155" : "#cbd5e1"}; z-index: 15;
  }
  .callout {
    position: absolute; transform: translate(-50%, -120%);
    padding: 3px 8px; border-radius: 5px;
    font-family: ui-monospace, monospace; font-size: 11px; font-weight: 800;
    color: #fff; background: #dc2626; box-shadow: 0 3px 10px rgba(220,38,38,0.38);
    white-space: nowrap; pointer-events: none; z-index: 18;
  }
  .callout-warn { background: #d97706; }
  .obj-label {
    position: absolute; transform: translate(-50%, -50%);
    font-family: ui-monospace, monospace; font-size: 10px; font-weight: 700;
    padding: 1px 5px; border-radius: 3px;
    background: ${isDark ? "rgba(15,23,42,0.75)" : "rgba(255,255,255,0.78)"};
    color: ${isDark ? "#e2e8f0" : "#0f172a"}; pointer-events: none; z-index: 12;
  }
</style>
</head>
<body>
  <div class="root ${scene.step_label && !isShowcase ? "has-step" : ""}">
    ${stepBanner}
    ${isShowcase ? "" : buildDiagnosticHudHtml(scene, opts)}
    <div class="viewport-wrap" id="viewport-wrap">
      ${isShowcase ? buildShowcaseHudHtml(scene, opts) : `<div class="view-tag">3D DIAGNOSTIC VIEW · ${escapeHtml(view.toUpperCase())}</div>`}
      ${!isShowcase && view === "composite" ? `<div class="inset-tag">PLAN TOP VIEW</div>` : ""}
      <canvas id="scene-canvas"></canvas>
    </div>
  </div>

<script type="module">
import * as THREE from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

const SCENE_DATA = ${JSON.stringify(scene)};
const VIEW = ${JSON.stringify(view)};
const IS_DARK = ${JSON.stringify(isDark)};
const IS_SHOWCASE = ${JSON.stringify(isShowcase)};
const HAS_HUD = ${JSON.stringify(opts.hud !== "0")};
const IS_ANIMATING = ${JSON.stringify(opts.animate === "1")};

const wrap = document.getElementById("viewport-wrap");
const canvas = document.getElementById("scene-canvas");
const W = wrap.clientWidth;
const H = wrap.clientHeight;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(1);
renderer.setSize(W, H, false);
renderer.setScissorTest(true);
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = IS_DARK ? 1.15 : 1.05;
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;

const threeScene = new THREE.Scene();
try {
  const pmrem = new THREE.PMREMGenerator(renderer);
  threeScene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  threeScene.environmentIntensity = IS_DARK ? 0.65 : 0.45;
} catch {
  // continue cleanly with directional + hemisphere lighting
}

const bmin = SCENE_DATA.bounds_min;
const bmax = SCENE_DATA.bounds_max;
const hmin = SCENE_DATA.hall_bounds_min || bmin;
const hmax = SCENE_DATA.hall_bounds_max || bmax;

const cx = (hmin[0] + hmax[0]) * 0.5;
const cy = (hmin[1] + hmax[1]) * 0.5;
const cz = (hmin[2] + hmax[2]) * 0.5;
const offset = new THREE.Vector3(cx, cy, cz);
const hallSpan = Math.max(6, Math.hypot(hmax[0] - hmin[0], hmax[1] - hmin[1], hmax[2] - hmin[2]));
const fullSpan = Math.max(hallSpan, Math.hypot(bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2]));

threeScene.fog = new THREE.Fog(IS_DARK ? 0x0b111c : 0xf2f6fa, fullSpan * 1.45, fullSpan * 4.5);

// Studio 3-point lighting + soft shadows
const hemi = new THREE.HemisphereLight(IS_DARK ? 0xcbd5e1 : 0xffffff, IS_DARK ? 0x1e293b : 0x94a3b8, IS_DARK ? 0.95 : 1.15);
threeScene.add(hemi);

const sun = new THREE.DirectionalLight(0xffffff, IS_DARK ? 1.8 : 1.65);
sun.position.set(hallSpan * 0.85, -hallSpan * 0.65, hallSpan * 1.25);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
const sBound = hallSpan * 0.72;
sun.shadow.camera.left = -sBound;
sun.shadow.camera.right = sBound;
sun.shadow.camera.top = sBound;
sun.shadow.camera.bottom = -sBound;
sun.shadow.camera.near = 0.5;
sun.shadow.camera.far = hallSpan * 4.0;
sun.shadow.bias = -0.0005;
threeScene.add(sun);

const rim = new THREE.DirectionalLight(IS_DARK ? 0x60a5fa : 0xe0f2fe, 0.55);
rim.position.set(-hallSpan * 0.8, hallSpan * 0.9, hallSpan * 0.6);
threeScene.add(rim);

// Shadow catcher ground + crisp subtle studio grid
const groundZ = bmin[2] - cz - 0.02;
const shadowFloor = new THREE.Mesh(
  new THREE.PlaneGeometry(fullSpan * 4, fullSpan * 4),
  new THREE.ShadowMaterial({ opacity: IS_DARK ? 0.35 : 0.11 }),
);
shadowFloor.position.set(0, 0, groundZ);
shadowFloor.receiveShadow = true;
threeScene.add(shadowFloor);

const grid = new THREE.GridHelper(
  Math.ceil(fullSpan * 1.6),
  32,
  IS_DARK ? 0x334155 : 0xcbd5e1,
  IS_DARK ? 0x1e293b : 0xe2e8f0,
);
grid.rotation.x = Math.PI / 2;
grid.position.set(0, 0, groundZ - 0.01);
grid.material.transparent = true;
grid.material.opacity = IS_SHOWCASE ? 0.36 : 0.55;
threeScene.add(grid);

function hexToInt(hex) {
  return parseInt(String(hex).replace("#", ""), 16);
}

function colorForObject(obj) {
  if (obj.status === "violation") return 0xdc2626;
  if (obj.status === "warning") return 0xd97706;
  if (obj.hex_color) return hexToInt(obj.hex_color);
  const cat = String(obj.category || "").toLowerCase();
  const disc = String(obj.discipline || "").toLowerCase();
  if (cat === "column" || disc === "structure") return 0x94a3b8;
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

function toNormalizedGeo(rawGeo) {
  const g = rawGeo.index ? rawGeo.toNonIndexed() : rawGeo;
  if (!g.getAttribute("normal")) g.computeVertexNormals();
  // Strip uv / extra attrs so mergeGeometries never rejects mismatched attributes
  for (const attrName of Object.keys(g.attributes)) {
    if (attrName !== "position" && attrName !== "normal") g.deleteAttribute(attrName);
  }
  return g;
}

function buildObjectGeometry(obj) {
  if (obj.kind === "box") {
    const [ox, oy, oz] = obj.origin_m;
    const [sx, sy, sz] = obj.size_m;
    const g = new THREE.BoxGeometry(sx, sy, sz);
    g.translate(ox + sx * 0.5 - cx, oy + sy * 0.5 - cy, oz + sz * 0.5 - cz);
    return toNormalizedGeo(g);
  }
  if (obj.kind === "cylinder") {
    const p0 = new THREE.Vector3(...obj.p0_m).sub(offset);
    const p1 = new THREE.Vector3(...obj.p1_m).sub(offset);
    const diff = p1.clone().sub(p0);
    const len = Math.max(0.05, diff.length());
    const g = new THREE.CylinderGeometry(obj.radius_m, obj.radius_m, len, 18);
    const quat = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), diff.normalize());
    g.applyQuaternion(quat);
    const mid = p0.clone().add(p1).multiplyScalar(0.5);
    g.translate(mid.x, mid.y, mid.z);
    return toNormalizedGeo(g);
  }
  if (obj.kind === "prism" && Array.isArray(obj.points_2d) && obj.points_2d.length >= 3) {
    const shape = new THREE.Shape();
    obj.points_2d.forEach(([px, py], idx) => {
      if (idx === 0) shape.moveTo(px - cx, py - cy);
      else shape.lineTo(px - cx, py - cy);
    });
    shape.closePath();
    const g = new THREE.ExtrudeGeometry(shape, { depth: obj.height_m || 0.05, bevelEnabled: false });
    g.translate(0, 0, (obj.z_m || 0.03) - cz);
    return toNormalizedGeo(g);
  }
  if (obj.kind === "polyline" && Array.isArray(obj.points_m) && obj.points_m.length >= 2) {
    const curve = new THREE.CatmullRomCurve3(obj.points_m.map((p) => new THREE.Vector3(...p).sub(offset)));
    return toNormalizedGeo(new THREE.TubeGeometry(curve, 32, obj.radius_m || 0.05, 12, false));
  }
  if (obj.kind === "mesh" && Array.isArray(obj.points) && Array.isArray(obj.faces)) {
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
    const raw = new THREE.BufferGeometry();
    raw.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    raw.setIndex(indices);
    const nonIdx = raw.toNonIndexed();
    nonIdx.computeVertexNormals();
    raw.dispose();
    return nonIdx;
  }
  return null;
}

// Group geometries by (layer_order, colorInt, ghost, opacity, isAlert) for batched PBR rendering
const layerGroups = new Map();
for (let i = 0; i <= 6; i++) {
  const grp = new THREE.Group();
  threeScene.add(grp);
  layerGroups.set(i, grp);
}

const buckets = new Map();
const labelTargets = [];
const allObjs = SCENE_DATA.objects || [];

// Optional architectural shell for derived-design / non-USD scenes
if (SCENE_DATA.shell && SCENE_DATA.source_kind !== "usd-scene") {
  const so = SCENE_DATA.shell.origin_m;
  const ss = SCENE_DATA.shell.size_m;
  const shellGeo = toNormalizedGeo(new THREE.BoxGeometry(ss[0], ss[1], ss[2]));
  shellGeo.translate(so[0] + ss[0] * 0.5 - cx, so[1] + ss[1] * 0.5 - cy, so[2] + ss[2] * 0.5 - cz);
  const shellMesh = new THREE.Mesh(
    shellGeo,
    new THREE.MeshStandardMaterial({
      color: IS_DARK ? 0x334155 : 0xcbd5e1,
      roughness: 0.8,
      transparent: true,
      opacity: 0.08,
      depthWrite: false,
      side: THREE.DoubleSide,
    }),
  );
  layerGroups.get(0).add(shellMesh);
  const shellEdges = new THREE.LineSegments(
    new THREE.EdgesGeometry(shellGeo, 25),
    new THREE.LineBasicMaterial({ color: IS_DARK ? 0x475569 : 0x94a3b8, transparent: true, opacity: 0.45 }),
  );
  layerGroups.get(0).add(shellEdges);
}

for (const obj of allObjs) {
  const geo = buildObjectGeometry(obj);
  if (!geo) continue;
  const layerOrder = Number.isInteger(obj.layer_order) ? obj.layer_order : (obj.ghost ? 1 : 2);
  const col = colorForObject(obj);
  const ghost = Boolean(obj.ghost) && obj.status !== "violation";
  const isAlert = obj.status === "violation";
  const opacity = Number(obj.opacity ?? (ghost ? 0.16 : 0.96));
  const key = [layerOrder, col, ghost ? 1 : 0, opacity.toFixed(2), isAlert ? 1 : 0].join(":");
  if (!buckets.has(key)) {
    buckets.set(key, { layerOrder, col, ghost, opacity, isAlert, geos: [] });
  }
  buckets.get(key).geos.push(geo);

  if (allObjs.length <= 35 && obj.kind === "box" && (!ghost || isAlert)) {
    const [ox, oy, oz] = obj.origin_m;
    const [sx, sy, sz] = obj.size_m;
    labelTargets.push({
      id: obj.id,
      pos: new THREE.Vector3(ox + sx * 0.5 - cx, oy + sy * 0.5 - cy, oz + sz + 0.15 - cz),
    });
  }
}

const layerMaterials = new Map();
for (let i = 0; i <= 6; i++) layerMaterials.set(i, []);

for (const bucket of buckets.values()) {
  const merged = bucket.geos.length === 1 ? bucket.geos[0] : mergeGeometries(bucket.geos, false);
  if (!merged) continue;
  const isTransparent = bucket.ghost || bucket.opacity < 0.99;
  const mat = new THREE.MeshStandardMaterial({
    color: bucket.col,
    roughness: bucket.ghost ? 0.85 : 0.36,
    metalness: bucket.ghost ? 0.05 : 0.18,
    emissive: bucket.isAlert ? 0x7f1d1d : 0x000000,
    emissiveIntensity: bucket.isAlert ? 0.55 : 0,
    transparent: isTransparent,
    opacity: bucket.opacity,
    depthWrite: !bucket.ghost,
    side: THREE.DoubleSide,
  });
  mat.userData.baseOpacity = bucket.opacity;
  const mesh = new THREE.Mesh(merged, mat);
  mesh.castShadow = !bucket.ghost;
  mesh.receiveShadow = true;
  layerGroups.get(bucket.layerOrder).add(mesh);
  layerMaterials.get(bucket.layerOrder).push(mat);

  if (bucket.ghost || bucket.isAlert || allObjs.length <= 40) {
    const lineMat = new THREE.LineBasicMaterial({
      color: bucket.isAlert ? 0xff4d4f : (IS_DARK ? 0x64748b : 0x94a3b8),
      transparent: true,
      opacity: bucket.isAlert ? 0.95 : (bucket.ghost ? 0.32 : 0.25),
    });
    lineMat.userData.baseOpacity = lineMat.opacity;
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(merged, 28), lineMat);
    layerGroups.get(bucket.layerOrder).add(edges);
    layerMaterials.get(bucket.layerOrder).push(lineMat);
  }
}

// Violation spheres & clash vectors
for (const m of SCENE_DATA.markers || []) {
  const at = new THREE.Vector3(...m.at).sub(offset);
  const sphere = new THREE.Mesh(
    new THREE.SphereGeometry(Math.max(0.18, hallSpan * 0.012), 16, 16),
    new THREE.MeshBasicMaterial({ color: 0xdc2626 }),
  );
  sphere.position.copy(at);
  layerGroups.get(6).add(sphere);
  if (m.kind === "clash_pair" && m.from && m.to) {
    const lineGeo = new THREE.BufferGeometry().setFromPoints([
      new THREE.Vector3(...m.from).sub(offset),
      new THREE.Vector3(...m.to).sub(offset),
    ]);
    layerGroups.get(6).add(new THREE.Line(lineGeo, new THREE.LineBasicMaterial({ color: 0xdc2626 })));
  }
}

function makeCamera(viewKind, vw, vh) {
  const aspect = vw / Math.max(1, vh);
  if (viewKind === "top" || viewKind === "front") {
    const halfH = hallSpan * 0.56;
    const cam = new THREE.OrthographicCamera(-halfH * aspect, halfH * aspect, halfH, -halfH, 0.1, fullSpan * 10);
    if (viewKind === "top") {
      cam.up.set(0, 1, 0);
      cam.position.set(0, -0.001, hallSpan * 1.4);
    } else {
      cam.up.set(0, 0, 1);
      cam.position.set(0, -hallSpan * 1.4, 0);
    }
    cam.lookAt(0, 0, 0);
    return cam;
  }
  const cam = new THREE.PerspectiveCamera(36, aspect, 0.2, fullSpan * 12);
  cam.up.set(0, 0, 1);
  if (viewKind === "closeup" && (SCENE_DATA.markers || []).length > 0) {
    const target = new THREE.Vector3(...SCENE_DATA.markers[0].at).sub(offset);
    cam.position.copy(target).add(new THREE.Vector3(hallSpan * 0.42, -hallSpan * 0.52, hallSpan * 0.36));
    cam.lookAt(target);
  } else if (viewKind === "corridor") {
    // Low architectural gallery perspective looking across MEP mains, racks & overhead busways
    const hz = Math.max(2.0, hmax[2] - hmin[2]);
    cam.fov = 44;
    cam.updateProjectionMatrix();
    cam.position.set(hallSpan * 0.38, -hallSpan * 0.40, hz * 0.52);
    const shiftX = IS_SHOWCASE && HAS_HUD ? -hallSpan * 0.18 : -hallSpan * 0.06;
    cam.lookAt(shiftX, hallSpan * 0.05, -hz * 0.04);
  } else if (viewKind === "hero") {
    // Offset slightly right if Showcase HUD sits on top-left so subject sits cleanly in center-right
    const targetOffset = IS_SHOWCASE && HAS_HUD ? new THREE.Vector3(-hallSpan * 0.10, 0, -hallSpan * 0.02) : new THREE.Vector3(0, 0, 0);
    cam.position.set(hallSpan * 0.72, -hallSpan * 0.86, hallSpan * 0.56);
    cam.lookAt(targetOffset);
  } else {
    cam.position.set(hallSpan * 0.82, -hallSpan * 0.98, hallSpan * 0.68);
    cam.lookAt(0, 0, 0);
  }
  return cam;
}

const mainViewKind = VIEW === "composite" ? "iso" : VIEW;
const mainCam = makeCamera(mainViewKind, W, H);

function renderFrame() {
  renderer.setViewport(0, 0, W, H);
  renderer.setScissor(0, 0, W, H);
  renderer.clear();
  renderer.render(threeScene, mainCam);

  if (!IS_SHOWCASE && VIEW === "composite") {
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
  }
}

if (!IS_SHOWCASE && VIEW === "composite") {
  const iw = Math.round(Math.min(380, W * 0.28));
  const ih = Math.round(Math.min(270, H * 0.27));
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

renderFrame();

if (!IS_SHOWCASE && !IS_ANIMATING) {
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
}

const LAYER_TITLES = [
  "LAYER 1/7 · SITE & ARCHITECTURAL SHELL",
  "LAYER 2/7 · STRUCTURE & FOUNDATIONS",
  "LAYER 3/7 · IT PODS, RACKS & PLANT",
  "LAYER 4/7 · LIQUID COOLING (TCS / FWS / CW)",
  "LAYER 5/7 · AIR & VENTILATION",
  "LAYER 6/7 · POWER, BUSWAYS & EARTHING",
  "LAYER 7/7 · FIRE, FUEL & TELECOM",
];

function smoothstep(a, b, x) {
  const t = Math.max(0, Math.min(1, (x - a) / Math.max(1e-6, b - a)));
  return t * t * (3 - 2 * t);
}

window.__TEXSYS_SET_ANIM_PROGRESS = (u) => {
  // Progressive layer reveal across u in [0, 0.52]
  let activeLayer = 0;
  for (let i = 0; i <= 6; i++) {
    const start = i * 0.068;
    const local = smoothstep(start, start + 0.085, u);
    const grp = layerGroups.get(i);
    grp.visible = local > 0.01;
    grp.position.z = (1 - local) * 1.4;
    if (local > 0.05) activeLayer = i;
    for (const mat of layerMaterials.get(i)) {
      mat.opacity = (mat.userData.baseOpacity ?? 1) * local;
    }
  }

  // Camera choreography: wide aerial orbit -> corridor glide -> settle on hero + audit card
  const hz = Math.max(2.0, hmax[2] - hmin[2]);
  if (u < 0.55) {
    const t = smoothstep(0.0, 0.55, u);
    const angle = -Math.PI * 0.36 + t * Math.PI * 0.42;
    const rad = hallSpan * (1.12 - 0.16 * t);
    const elev = hallSpan * (0.68 - 0.14 * t);
    mainCam.position.set(Math.cos(angle) * rad, Math.sin(angle) * rad, elev);
    mainCam.lookAt(0, 0, 0);
  } else if (u < 0.82) {
    const t = smoothstep(0.55, 0.82, u);
    const pA = new THREE.Vector3(
      Math.cos(-Math.PI * 0.36 + Math.PI * 0.42) * (hallSpan * 0.96),
      Math.sin(-Math.PI * 0.36 + Math.PI * 0.42) * (hallSpan * 0.96),
      hallSpan * 0.54,
    );
    const pB = new THREE.Vector3(hallSpan * 0.48, -hallSpan * 0.42, hz * 0.65);
    mainCam.position.lerpVectors(pA, pB, t);
    const lookB = new THREE.Vector3(-hallSpan * 0.06, 0.04 * hallSpan, 0);
    mainCam.lookAt(lookB.multiplyScalar(t));
  } else {
    const t = smoothstep(0.82, 1.0, u);
    const pB = new THREE.Vector3(hallSpan * 0.48, -hallSpan * 0.42, hz * 0.65);
    const pC = new THREE.Vector3(hallSpan * 0.68, -hallSpan * 0.82, hallSpan * 0.54);
    mainCam.position.lerpVectors(pB, pC, t);
    const target = IS_SHOWCASE && HAS_HUD ? new THREE.Vector3(-hallSpan * 0.10 * t, 0, 0) : new THREE.Vector3(0, 0, 0);
    mainCam.lookAt(target);
  }

  const card = document.getElementById("showcase-card");
  if (card) {
    const cardVis = smoothstep(0.78, 0.90, u);
    card.style.opacity = cardVis.toFixed(3);
    card.style.transform = "translateY(" + ((1 - cardVis) * 14).toFixed(1) + "px)";
  }
  const pill = document.getElementById("anim-pill");
  if (pill) {
    if (u >= 0.78) {
      pill.textContent = "COORDINATED AUDIT COMPLETE · 0 HARD CLASHES";
      pill.style.opacity = (1 - smoothstep(0.85, 0.95, u)).toFixed(3);
    } else if (u >= 0.54) {
      pill.textContent = "MEP GALLERY · LIQUID LOOPS + A/B BUSWAYS + FIRE";
      pill.style.opacity = "1";
    } else {
      pill.textContent = LAYER_TITLES[activeLayer] || LAYER_TITLES[0];
      pill.style.opacity = "1";
    }
  }

  renderFrame();
};

window.__TEXSYS_RENDER_DONE = true;
</script>
</body>
</html>`;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (!opts.scene || !opts.output) {
    console.error("Usage: render_scene_headless.mjs --scene <json> --output <png|frames_dir>");
    process.exit(2);
  }
  const width = Number(opts.width) || 1920;
  const height = Number(opts.height) || 1080;
  const isAnim = opts.animate === "1";
  const totalFrames = Math.max(2, Number(opts.frames) || 360);
  const scene = JSON.parse(fs.readFileSync(opts.scene, "utf8"));
  const html = buildHtml(scene, { ...opts, width, height });

  const server = http.createServer((req, res) => {
    const reqUrl = decodeURIComponent((req.url || "/").split("?")[0]);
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
    await page.waitForFunction(() => window.__TEXSYS_RENDER_DONE === true, null, {
      timeout: 30000,
    });

    if (isAnim) {
      fs.mkdirSync(opts.output, { recursive: true });
      for (let i = 0; i < totalFrames; i++) {
        const u = i / Math.max(1, totalFrames - 1);
        await page.evaluate((progress) => window.__TEXSYS_SET_ANIM_PROGRESS(progress), u);
        const framePath = path.join(opts.output, `frame_${String(i).padStart(4, "0")}.jpg`);
        await page.screenshot({ path: framePath, type: "jpeg", quality: 92 });
      }
    } else {
      await page.waitForTimeout(120);
      await page.screenshot({ path: opts.output, type: "png" });
    }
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
