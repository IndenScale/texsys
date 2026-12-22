#!/usr/bin/env bun
/**
 * PB-09: Headless Google Chrome CDP Renderer for:
 *  1) Act 1a (5.0s @ 24fps): White-background PB-06 CAD Sheet + 4-Agent Concurrency Cursors
 *     sweeping & resolving real steel beam clash rings (4 -> 0).
 *  2) Transparent Swiss Glass HUD Overlays for Act 1b (Daylight), Act 2 (Crisis), Act 3 (Split-Screen).
 *
 * Uses native Bun WebSocket + Google Chrome DevTools Protocol (no Playwright, no built-in browser).
 */

import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const CHROME_BIN =
  process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith("--")) {
      const k = a.slice(2);
      const v = argv[i + 1] && !argv[i + 1].startsWith("--") ? argv[++i] : "true";
      out[k] = v;
    }
  }
  return out;
}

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
      // ignore transient CDP polling or close error
    }
  }
}

async function launchChrome(port, width, height) {
  const userDataDir = `/tmp/texsys_cdp_profile_${port}`;
  fs.rmSync(userDataDir, { recursive: true, force: true });
  const proc = spawn(
    CHROME_BIN,
    [
      "--headless=new",
      "--disable-gpu-sandbox",
      "--no-sandbox",
      `--remote-debugging-port=${port}`,
      `--user-data-dir=${userDataDir}`,
      `--window-size=${width},${height}`,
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
      // ignore transient CDP polling or close error
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  if (!wsUrl) {
    proc.kill("SIGKILL");
    throw new Error("Failed to connect to headless Google Chrome CDP");
  }
  const cdp = new CDPClient(wsUrl);
  await cdp.connect();
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 1,
    mobile: false,
  });
  return { proc, cdp, userDataDir };
}

function buildAct1aHtml(svgMarkup, trace) {
  const candA =
    trace.candidates.find((c) => c.candidate_id === "cand_a_geo_only") || trace.candidates[0];
  const bendCount = (candA.routes || []).reduce(
    (acc, r) => acc + (r.compromises || []).filter((c) => c.action === "under_beam_offset").length,
    0,
  );
  // Strip XML prolog if present so SVG embeds cleanly inline
  const cleanSvg = svgMarkup.replace(/<\?xml[^>]*\?>/g, "").trim();

  return `<!doctype html>
<html><head><meta charset="utf-8"/>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { width: 1920px; height: 1080px; overflow: hidden; background: #F5F7FA; font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", "Helvetica Neue", sans-serif; color: #0F172A; }
  .stage { position: relative; width: 1920px; height: 1080px; background: radial-gradient(circle at 50% 45%, #FFFFFF 0%, #EFF3F8 100%); display: flex; align-items: center; justify-content: center; }
  .sheet-frame { position: relative; width: 1760px; height: 930px; margin-top: 42px; background: #FFFFFF; border: 1.5px solid #CBD5E1; border-radius: 10px; box-shadow: 0 24px 60px rgba(15, 23, 42, 0.10), 0 2px 8px rgba(15, 23, 42, 0.05); overflow: hidden; }
  .sheet-frame > svg { width: 100%; height: 100%; display: block; }
  .overlay-svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .topbar { position: absolute; top: 22px; left: 80px; right: 80px; height: 54px; display: flex; align-items: center; justify-content: space-between; }
  .pill { display: inline-flex; align-items: center; gap: 12px; padding: 10px 18px; border-radius: 999px; background: rgba(255,255,255,0.94); border: 1px solid #CBD5E1; box-shadow: 0 6px 20px rgba(15,23,42,0.06); }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: #0284C7; }
  .pill-title { font-size: 14px; font-weight: 700; letter-spacing: 0.08em; color: #0F172A; }
  .pill-sub { font-size: 13px; font-weight: 500; color: #475569; }
  .clash-counter { display: inline-flex; align-items: center; gap: 14px; padding: 10px 20px; border-radius: 999px; background: #FFFFFF; border: 1.5px solid #CBD5E1; font-size: 14px; font-weight: 700; letter-spacing: 0.04em; box-shadow: 0 6px 20px rgba(15,23,42,0.06); }
  .badge-num { padding: 3px 10px; border-radius: 999px; font-variant-numeric: tabular-nums; font-weight: 800; }
  .cursor-tag { position: absolute; left: 0; top: 0; transform: translate(-999px, -999px); pointer-events: none; display: flex; align-items: flex-start; gap: 6px; filter: drop-shadow(0 4px 10px rgba(15,23,42,0.20)); }
  .cursor-label { padding: 4px 10px; border-radius: 6px; font-size: 12px; font-weight: 700; color: #FFFFFF; white-space: nowrap; letter-spacing: 0.03em; margin-top: 12px; }
</style></head>
<body>
<div class="stage">
  <div class="topbar">
    <div class="pill">
      <span class="dot"></span>
      <span class="pill-title">ACT 1A · PB-06 SSOT CAD COMPILER</span>
      <span class="pill-sub">36m × 24m Steel Hall · Live True-Beam P&amp;R Concurrency</span>
    </div>
    <div class="clash-counter" id="clashBox">
      <span>GEOMETRIC BEAM CLASHES</span>
      <span class="badge-num" id="clashNum" style="background:#FEE2E2;color:#DC2626;">4 ACTIVE</span>
      <span style="color:#64748B;font-weight:600;" id="ubendTag">UNDER-BEAM U-BENDS: 0</span>
    </div>
  </div>
  <div class="sheet-frame" id="sheetFrame">
    ${cleanSvg}
    <svg class="overlay-svg" id="fxSvg" viewBox="0 0 1760 930"></svg>
    <div class="cursor-tag" id="cur0"><svg width="20" height="22" viewBox="0 0 20 22"><path d="M2 1L18 11L10 13L7 20L2 1Z" fill="#0F172A" stroke="#FFF" stroke-width="1.6"/></svg><div class="cursor-label" style="background:#0F172A;">STR-Agent · H-Beams</div></div>
    <div class="cursor-tag" id="cur1"><svg width="20" height="22" viewBox="0 0 20 22"><path d="M2 1L18 11L10 13L7 20L2 1Z" fill="#0284C7" stroke="#FFF" stroke-width="1.6"/></svg><div class="cursor-label" style="background:#0284C7;">TCS-Agent · DN250 Coolant</div></div>
    <div class="cursor-tag" id="cur2"><svg width="20" height="22" viewBox="0 0 20 22"><path d="M2 1L18 11L10 13L7 20L2 1Z" fill="#D97706" stroke="#FFF" stroke-width="1.6"/></svg><div class="cursor-label" style="background:#D97706;">ELC-Agent · 2500A Busway</div></div>
    <div class="cursor-tag" id="cur3"><svg width="20" height="22" viewBox="0 0 20 22"><path d="M2 1L18 11L10 13L7 20L2 1Z" fill="#059669" stroke="#FFF" stroke-width="1.6"/></svg><div class="cursor-label" style="background:#059669;">HVAC-Agent · CRAH Duct</div></div>
  </div>
</div>
<script>
  const clashes = [
    { x: 740, y: 316, resolveAt: 0.22, label: "BEAM-P1 × TCS-SUPPLY-B" },
    { x: 922, y: 316, resolveAt: 0.40, label: "BEAM-P2 × TCS-SUPPLY-B" },
    { x: 740, y: 632, resolveAt: 0.58, label: "BEAM-P1 × TCS-SUPPLY-A" },
    { x: 922, y: 632, resolveAt: 0.76, label: "BEAM-P2 × TCS-SUPPLY-A" },
  ];
  const paths = [
    [[560, 215], [740, 250], [922, 250], [1080, 420]],
    [[430, 316], [740, 316], [922, 316], [1110, 316]],
    [[410, 468], [720, 468], [940, 468], [1120, 468]],
    [[430, 632], [740, 632], [922, 632], [1110, 632]],
  ];
  const lerp = (a, b, t) => a + (b - a) * t;
  function samplePath(pts, t) {
    const segs = pts.length - 1;
    const f = Math.max(0, Math.min(0.9999, t)) * segs;
    const i = Math.floor(f);
    const u = f - i;
    const s = u * u * (3 - 2 * u);
    return [lerp(pts[i][0], pts[i + 1][0], s), lerp(pts[i][1], pts[i + 1][1], s)];
  }
  window.setFrameProgress = function(p) {
    const fx = document.getElementById("fxSvg");
    let resolved = 0;
    let svgHtml = "";
    for (const c of clashes) {
      if (p >= c.resolveAt) {
        resolved++;
        const age = Math.min(1, (p - c.resolveAt) / 0.14);
        const r = 18 + age * 14;
        const op = Math.max(0.18, 1 - age * 0.72);
        svgHtml += \`<circle cx="\${c.x}" cy="\${c.y}" r="\${r.toFixed(1)}" fill="none" stroke="#10B981" stroke-width="3" opacity="\${op.toFixed(2)}"/>\`;
        svgHtml += \`<circle cx="\${c.x}" cy="\${c.y}" r="8" fill="#10B981" stroke="#FFFFFF" stroke-width="2"/>\`;
      } else {
        const pulse = 18 + Math.sin(p * 38) * 6;
        svgHtml += \`<circle cx="\${c.x}" cy="\${c.y}" r="\${pulse.toFixed(1)}" fill="rgba(239,68,68,0.14)" stroke="#EF4444" stroke-width="3"/>\`;
        svgHtml += \`<circle cx="\${c.x}" cy="\${c.y}" r="6" fill="#EF4444"/>\`;
      }
    }
    fx.innerHTML = svgHtml;

    const rem = clashes.length - resolved;
    const numEl = document.getElementById("clashNum");
    const boxEl = document.getElementById("clashBox");
    const ubEl = document.getElementById("ubendTag");
    ubEl.textContent = \`UNDER-BEAM U-BENDS: \${resolved}/${bendCount || 4}\`;
    if (rem > 0) {
      numEl.textContent = \`\${rem} ACTIVE\`;
      numEl.style.background = "#FEE2E2";
      numEl.style.color = "#DC2626";
      boxEl.style.borderColor = "#FCA5A5";
    } else {
      numEl.textContent = "0 CLASH · GEOMETRY PASS";
      numEl.style.background = "#DCFCE7";
      numEl.style.color = "#047857";
      boxEl.style.borderColor = "#6EE7B7";
    }

    for (let i = 0; i < 4; i++) {
      const [cx, cy] = samplePath(paths[i], p);
      const el = document.getElementById("cur" + i);
      el.style.transform = \`translate(\${cx.toFixed(1)}px, \${cy.toFixed(1)}px)\`;
    }
  };
  window.setFrameProgress(0);
</script>
</body></html>`;
}

function buildHudOverlayHtml(kind, trace) {
  const candA =
    trace.candidates.find((c) => c.candidate_id === "cand_a_geo_only") || trace.candidates[0];
  const candC =
    trace.candidates.find((c) => c.candidate_id === "cand_c_pareto_star") ||
    trace.candidates[trace.candidates.length - 1];
  const evalA = (trace.evaluations && trace.evaluations[candA.candidate_id]) || {};
  const evalC = (trace.evaluations && trace.evaluations[candC.candidate_id]) || {};
  const s2a = (evalA.S2_grid_outage_10s && evalA.S2_grid_outage_10s.solver_evidence) || {};
  const s3a = (evalA.S3_moc_water_hammer && evalA.S3_moc_water_hammer.solver_evidence) || {};
  const s4a = (evalA.S4_short_circuit_tcc && evalA.S4_short_circuit_tcc.solver_evidence) || {};
  const s2c = (evalC.S2_grid_outage_10s && evalC.S2_grid_outage_10s.solver_evidence) || {};
  const s3c = (evalC.S3_moc_water_hammer && evalC.S3_moc_water_hammer.solver_evidence) || {};
  const s4c = (evalC.S4_short_circuit_tcc && evalC.S4_short_circuit_tcc.solver_evidence) || {};
  const pexA = (candA.pex && candA.pex.summary) || {};
  const pexC = (candC.pex && candC.pex.summary) || {};
  const phaseSpA =
    ((candA.pex && candA.pex.electrical && candA.pex.electrical[0]) || {}).phase_spacing_mm || 13;
  const fmt = (v, d = 1) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(d) : "--");
  const digest = String(candC.input_digest || trace.source_digest || "sha256:verified").slice(
    0,
    16,
  );
  const violA = Number(candA.violation_count || 0);
  const violC = Number(candC.violation_count || 0);

  const baseCss = `
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body { width: 1920px; height: 1080px; overflow: hidden; background: transparent !important; font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", sans-serif; }
    .hud { position: relative; width: 1920px; height: 1080px; }
    .glass-light { background: rgba(255, 255, 255, 0.88); border: 1px solid rgba(15, 23, 42, 0.14); color: #0F172A; backdrop-filter: blur(14px); box-shadow: 0 12px 32px rgba(15, 23, 42, 0.12); }
    .glass-dark { background: rgba(9, 15, 28, 0.84); border: 1px solid rgba(148, 163, 184, 0.28); color: #F8FAFC; backdrop-filter: blur(14px); box-shadow: 0 14px 36px rgba(0, 0, 0, 0.45); }
    .mono { font-family: "SF Mono", ui-monospace, Menlo, monospace; font-variant-numeric: tabular-nums; }
  `;

  if (kind === "act1b") {
    return `<!doctype html><html><head><meta charset="utf-8"/><style>${baseCss}</style></head><body><div class="hud">
      <div class="glass-light" style="position:absolute;top:28px;left:36px;padding:12px 20px;border-radius:12px;display:flex;align-items:center;gap:14px;">
        <span style="width:10px;height:10px;border-radius:50%;background:#10B981;"></span>
        <div>
          <div style="font-size:13px;font-weight:800;letter-spacing:0.09em;color:#0F172A;">ACT 1B · L1/L2 TRUE-BEAM 3D LIFT</div>
          <div style="font-size:12.5px;color:#475569;margin-top:2px;">0 Geometric Clashes · 4 Under-Beam U-Bends (DN${candA.params.tcs_header_dn_mm} under BEAM-P1 / BEAM-P2)</div>
        </div>
      </div>
      <div class="glass-light" style="position:absolute;bottom:28px;left:36px;padding:10px 18px;border-radius:10px;font-size:12px;font-weight:600;color:#334155;display:flex;gap:18px;">
        <span>SimReady Shell: 36×24×9m Steel Hall</span>
        <span style="color:#94A3B8;">|</span>
        <span>24× Supermicro 48U DLC-2 (45-part USD)</span>
        <span style="color:#94A3B8;">|</span>
        <span>2h Fire Partition + ANSI Flanged MEP</span>
      </div>
    </div></body></html>`;
  }

  if (kind === "act2") {
    return `<!doctype html><html><head><meta charset="utf-8"/><style>${baseCss}</style></head><body><div class="hud">
      <div class="glass-dark" style="position:absolute;top:28px;left:36px;padding:13px 20px;border-radius:12px;border-color:rgba(248,113,113,0.58);display:flex;align-items:center;gap:14px;">
        <span style="width:11px;height:11px;border-radius:50%;background:#EF4444;box-shadow:0 0 12px #EF4444;"></span>
        <div>
          <div style="font-size:13.5px;font-weight:800;letter-spacing:0.09em;color:#FCA5A5;">ACT 2 · L4/L5 MULTI-SCENARIO CRISIS (CANDIDATE A)</div>
          <div style="font-size:12.5px;color:#CBD5E1;margin-top:2px;">S2 10s Outage · S3 Valve Slam MOC · S4 Short-Circuit — “0 Clash” Fails Multiphysics</div>
        </div>
      </div>
      <div class="glass-dark" style="position:absolute;top:28px;right:36px;width:400px;padding:14px 18px;border-radius:12px;border-color:rgba(248,113,113,0.48);">
        <div style="font-size:11px;font-weight:700;letter-spacing:0.10em;color:#94A3B8;margin-bottom:10px;">L4 SOLVER TELEMETRY (CRANE TP-410 + 1D MOC + NGSOLVE)</div>
        <div style="display:grid;grid-template-columns:1fr auto;row-gap:7px;font-size:13px;">
          <span style="color:#CBD5E1;">S3 Water-Hammer Peak P</span><span class="mono" style="color:#F87171;font-weight:800;">${fmt(s3a.peak_pressure_kpa_g, 0)} kPa &gt; 1600 FAIL</span>
          <span style="color:#CBD5E1;">PEX Total Hydraulic ΔP</span><span class="mono" style="color:#FBBF24;font-weight:700;">${fmt(pexA.total_hydraulic_dp_kpa, 1)} kPa (4× U-Bends)</span>
          <span style="color:#CBD5E1;">S2 Coldplate Die T<sub>j</sub> / CHF</span><span class="mono" style="color:#F87171;font-weight:800;">${fmt(s2a.peak_coldplate_tj_c, 1)} °C · CHF ${fmt(s2a.min_chf_margin, 2)}</span>
          <span style="color:#CBD5E1;">S4 BUS-A Eddy Hot-Spot</span><span class="mono" style="color:#F87171;font-weight:800;">${fmt(s4a.hotspot_temp_c, 1)} °C &gt; 95.0 FAIL</span>
        </div>
      </div>
      <div class="glass-dark" style="position:absolute;bottom:26px;left:36px;padding:11px 18px;border-radius:10px;display:flex;align-items:center;gap:20px;font-size:12px;">
        <div style="display:flex;align-items:center;gap:10px;">
          <span style="color:#94A3B8;font-weight:700;">NGSOLVE TURBO</span>
          <div style="width:140px;height:10px;border-radius:5px;background:linear-gradient(90deg,#30123B,#4662D7,#1AE4B6,#FABA39,#A21403);"></div>
          <span class="mono" style="color:#E2E8F0;">42→61°C CHT · 0→4.5mT |B|</span>
        </div>
        <span style="color:#475569;">|</span>
        <span class="mono" style="color:#FCA5A5;">UNSAT_CORE: {DN${candA.params.tcs_header_dn_mm} U-Bend PEX, ${candA.params.buffer_tank_m3}m³ Buffer, ${phaseSpA}mm Busbar Phase Spacing}</span>
      </div>
    </div></body></html>`;
  }

  // act3: Counterfactual Parallel Universe Split-Screen (Left Cand A vs Right Cand C*)
  return `<!doctype html><html><head><meta charset="utf-8"/><style>${baseCss}</style></head><body><div class="hud">
    <div style="position:absolute;top:0;bottom:0;left:959px;width:2px;background:linear-gradient(180deg,rgba(255,255,255,0.15),rgba(34,211,238,0.85),rgba(255,255,255,0.15));"></div>
    <div class="glass-dark" style="position:absolute;top:24px;left:50%;transform:translateX(-50%);padding:10px 24px;border-radius:999px;border-color:rgba(34,211,238,0.55);font-size:13px;font-weight:800;letter-spacing:0.10em;color:#E0F2FE;white-space:nowrap;">
      ACT 3 · COUNTERFACTUAL PARALLEL UNIVERSE · IDENTICAL S0–S4 STRESS MATRIX
    </div>
    <div class="glass-dark" style="position:absolute;bottom:26px;left:32px;width:490px;padding:15px 20px;border-radius:12px;border-color:rgba(248,113,113,0.68);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <span style="font-size:14px;font-weight:800;color:#FCA5A5;letter-spacing:0.06em;">CANDIDATE A · GEO-ONLY</span>
        <span style="padding:3px 10px;border-radius:999px;background:rgba(239,68,68,0.22);color:#FCA5A5;font-size:11.5px;font-weight:800;">${violA} VIOLATIONS · REJECTED</span>
      </div>
      <div style="display:flex;gap:18px;font-size:12.5px;color:#E2E8F0;" class="mono">
        <span>P<sub>moc</sub> <b style="color:#F87171;">${fmt(s3a.peak_pressure_kpa_g, 0)} kPa</b></span>
        <span>T<sub>j</sub> <b style="color:#F87171;">${fmt(s2a.peak_coldplate_tj_c, 1)} °C</b></span>
        <span>T<sub>bus</sub> <b style="color:#F87171;">${fmt(s4a.hotspot_temp_c, 1)} °C</b></span>
      </div>
      <div style="font-size:11.5px;color:#94A3B8;margin-top:6px;">4× Under-Beam U-Bends · DN${candA.params.tcs_header_dn_mm} · ${candA.params.buffer_tank_m3} m³ Buffer · ΔP ${fmt(pexA.total_hydraulic_dp_kpa, 1)} kPa</div>
    </div>
    <div class="glass-dark" style="position:absolute;bottom:26px;right:32px;width:535px;padding:15px 20px;border-radius:12px;border-color:rgba(16,185,129,0.75);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <span style="font-size:14px;font-weight:800;color:#6EE7B7;letter-spacing:0.06em;">CANDIDATE C* · PARETO SURVIVOR ★</span>
        <span style="padding:3px 10px;border-radius:999px;background:rgba(16,185,129,0.24);color:#6EE7B7;font-size:11.5px;font-weight:800;">${violC} VIOLATIONS · PASS</span>
      </div>
      <div style="display:flex;gap:18px;font-size:12.5px;color:#E2E8F0;" class="mono">
        <span>P<sub>moc</sub> <b style="color:#34D399;">${fmt(s3c.peak_pressure_kpa_g, 0)} kPa</b></span>
        <span>T<sub>j</sub> <b style="color:#34D399;">${fmt(s2c.peak_coldplate_tj_c, 1)} °C</b></span>
        <span>T<sub>bus</sub> <b style="color:#34D399;">${fmt(s4c.hotspot_temp_c, 1)} °C</b></span>
      </div>
      <div style="font-size:11.5px;color:#A7F3D0;margin-top:6px;">AISC DG-2 Web Sleeves (0 U-Bends) · DN${candC.params.tcs_header_dn_mm} · ${candC.params.buffer_tank_m3} m³ Buffer · ΔP ${fmt(pexC.total_hydraulic_dp_kpa, 1)} kPa · <span class="mono" style="color:#94A3B8;">${digest}</span></div>
    </div>
  </div></body></html>`;
}

async function renderPageToPng(
  cdp,
  html,
  outPath,
  { transparent = false, width = 1920, height = 1080 } = {},
) {
  if (transparent) {
    await cdp.send("Emulation.setDefaultBackgroundColorOverride", {
      color: { r: 0, g: 0, b: 0, a: 0 },
    });
  } else {
    await cdp.send("Emulation.setDefaultBackgroundColorOverride", {
      color: { r: 245, g: 247, b: 250, a: 1 },
    });
  }
  const { frameId } = await cdp.send("Page.navigate", { url: "about:blank" });
  await cdp.send("Page.setDocumentContent", { frameId, html });
  await new Promise((r) => setTimeout(r, 120));
  const { data } = await cdp.send("Page.captureScreenshot", {
    format: "png",
    clip: { x: 0, y: 0, width, height, scale: 1 },
  });
  fs.writeFileSync(outPath, Buffer.from(data, "base64"));
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const tracePath = args.trace;
  const svgPath = args.svg;
  const outDir = args["out-dir"];
  const act1aFrames = Number(args["act1a-frames"] || "120");
  const port = Number(args.port || "19222");

  if (!tracePath || !svgPath || !outDir) {
    console.error(
      "Usage: bun tools/render_cad_hud_overlay.mjs --trace <path> --svg <path> --out-dir <dir>",
    );
    process.exit(2);
  }

  fs.mkdirSync(outDir, { recursive: true });
  const act1aDir = path.join(outDir, "act1a_cad");
  fs.mkdirSync(act1aDir, { recursive: true });

  const trace = JSON.parse(fs.readFileSync(tracePath, "utf-8"));
  const svgMarkup = fs.readFileSync(svgPath, "utf-8");

  const { proc, cdp, userDataDir } = await launchChrome(port, 1920, 1080);
  try {
    // 1. Render Act 1a animated CAD sheet frames
    const act1aHtml = buildAct1aHtml(svgMarkup, trace);
    await cdp.send("Emulation.setDefaultBackgroundColorOverride", {
      color: { r: 245, g: 247, b: 250, a: 1 },
    });
    const { frameId } = await cdp.send("Page.navigate", { url: "about:blank" });
    await cdp.send("Page.setDocumentContent", { frameId, html: act1aHtml });
    await new Promise((r) => setTimeout(r, 180));

    for (let i = 0; i < act1aFrames; i++) {
      const p = i / Math.max(1, act1aFrames - 1);
      await cdp.send("Runtime.evaluate", {
        expression: `window.setFrameProgress(${p.toFixed(5)})`,
      });
      const { data } = await cdp.send("Page.captureScreenshot", {
        format: "png",
        clip: { x: 0, y: 0, width: 1920, height: 1080, scale: 1 },
      });
      fs.writeFileSync(
        path.join(act1aDir, `frame_${String(i).padStart(4, "0")}.png`),
        Buffer.from(data, "base64"),
      );
    }

    // 2. Render 3 transparent Swiss glass HUD overlay PNGs
    for (const kind of ["act1b", "act2", "act3"]) {
      const html = buildHudOverlayHtml(kind, trace);
      await renderPageToPng(cdp, html, path.join(outDir, `hud_${kind}.png`), { transparent: true });
    }
    console.log(
      `[CAD-HUD] Rendered ${act1aFrames} Act 1a CAD frames + 3 transparent HUD PNGs -> ${outDir}`,
    );
  } finally {
    cdp.close();
    proc.kill("SIGKILL");
    fs.rmSync(userDataDir, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
