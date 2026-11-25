"""Self-contained interactive 4-panel multiphysics animation viewer builder.

Generates a single zero-dependency HTML file (`tray-hotswap-studio.html`) featuring:
1. Interactive 3D Orbit Rack + 18 Compute Trays + 9 NVSwitch Trays + 22-node Supply/Return Manifolds
   with real mechanical tray slide-out/in displacement, BMQC coupler state, live water-hammer pressure
   wave coloring along the vertical manifolds, and GPU Tj thermal coloring.
2. Live 2D Vertical Manifold Pressure-Wave Profile P(z) + BMQC Valve Stroke + CDU Pump Gauge.
3. Live Tray FSM State Diagram + 7 Safety Interlock LEDs + Timestamped Event Log.
4. Synchronized 4-Trace Engineering Time-Series Charts with interactive playhead and 0.05x slow-mo.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .pex_geometry import ExtractedRackPhysics


def export_interactive_viewer(
  pex: ExtractedRackPhysics,
  results: list[dict[str, Any]],
  scenarios_meta: dict[str, dict[str, str]],
  out_path: Path,
) -> Path:
  bundle = {
    "pex": pex.as_dict(),
    "limits": pex.raw["limits"],
    "rack": pex.raw["rack"],
    "scenarios": [
      {
        "id": r["scenario_id"],
        "name": r["scenario_name"],
        "category": scenarios_meta[r["scenario_id"]]["category"],
        "description": scenarios_meta[r["scenario_id"]]["description"],
        "expected_status": scenarios_meta[r["scenario_id"]]["expected_status"],
        "status": r["status"],
        "target_trays": r["target_trays"],
        "wave_speed_m_s": r["wave_speed_m_s"],
        "dt_moc_ms": r["dt_moc_ms"],
        "checks": r["checks"],
        "events": r["events"],
        "frames": r["frames"],
      }
      for r in results
    ],
  }
  data_json = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))

  html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>TexSys · 计算托盘热插拔多物理场仿真工作台</title>
<style>
  :root {{
    --bg: #0b1018;
    --panel: #121a26;
    --panel-border: #223047;
    --text: #e6edf7;
    --muted: #8fa3bf;
    --accent: #38bdf8;
    --pass: #22c55e;
    --fail: #ef4444;
    --warn: #f59e0b;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }}
  header {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 16px;
    background: #0f1622;
    border-bottom: 1px solid var(--panel-border);
    gap: 12px;
    flex-wrap: wrap;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 10px;
  }}
  .brand h1 {{
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.3px;
  }}
  .pill {{
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 999px;
    font-weight: 600;
    border: 1px solid var(--panel-border);
    background: #172233;
    color: var(--accent);
  }}
  .pill.pass {{ background: rgba(34,197,94,0.14); color: var(--pass); border-color: rgba(34,197,94,0.4); }}
  .pill.fail {{ background: rgba(239,68,68,0.14); color: var(--fail); border-color: rgba(239,68,68,0.4); }}
  .controls {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }}
  select, button {{
    background: #182334;
    color: var(--text);
    border: 1px solid #2b3d57;
    border-radius: 6px;
    padding: 5px 10px;
    font-size: 12px;
    cursor: pointer;
  }}
  button:hover, select:hover {{ border-color: var(--accent); }}
  button.primary {{ background: #0284c7; border-color: #38bdf8; color: #fff; font-weight: 600; }}
  button.active {{ background: #1e3a5f; border-color: var(--accent); color: var(--accent); }}
  .timeline-bar {{
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 8px 16px;
    background: #0e141f;
    border-bottom: 1px solid var(--panel-border);
  }}
  .timeline-bar input[type="range"] {{
    flex: 1;
    accent-color: var(--accent);
  }}
  .time-readout {{
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 12px;
    color: var(--accent);
    min-width: 150px;
  }}
  .desc-bar {{
    padding: 6px 16px;
    font-size: 12px;
    color: var(--muted);
    background: #0d131d;
    border-bottom: 1px solid var(--panel-border);
    display: flex;
    justify-content: space-between;
    gap: 12px;
  }}
  main {{
    flex: 1;
    display: grid;
    grid-template-columns: 1.25fr 0.95fr 1.15fr;
    grid-template-rows: 1fr 0.88fr;
    gap: 8px;
    padding: 8px;
    min-height: 0;
  }}
  .card {{
    background: var(--panel);
    border: 1px solid var(--panel-border);
    border-radius: 8px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    min-height: 0;
  }}
  .card-hdr {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 7px 11px;
    border-bottom: 1px solid var(--panel-border);
    font-size: 12px;
    font-weight: 600;
    background: #151f2e;
  }}
  .card-hdr span.sub {{ font-weight: 400; color: var(--muted); font-size: 11px; }}
  .card-body {{ flex: 1; position: relative; min-height: 0; overflow: hidden; }}
  #card-3d {{ grid-column: 1 / 2; grid-row: 1 / 3; }}
  #card-wave {{ grid-column: 2 / 3; grid-row: 1 / 2; }}
  #card-fsm {{ grid-column: 3 / 4; grid-row: 1 / 2; }}
  #card-charts {{ grid-column: 2 / 4; grid-row: 2 / 3; }}
  canvas {{ width: 100%; height: 100%; display: block; }}
  .fsm-wrap {{
    display: flex;
    flex-direction: column;
    height: 100%;
    padding: 8px 10px;
    gap: 8px;
    overflow: hidden;
  }}
  .fsm-nodes {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 5px;
  }}
  .fsm-node {{
    text-align: center;
    font-size: 10px;
    padding: 5px 4px;
    border-radius: 5px;
    background: #162030;
    border: 1px solid #26364d;
    color: var(--muted);
    font-family: ui-monospace, monospace;
    transition: all 0.12s;
  }}
  .fsm-node.active {{
    background: rgba(56,189,248,0.2);
    border-color: var(--accent);
    color: #fff;
    font-weight: 700;
    box-shadow: 0 0 10px rgba(56,189,248,0.35);
  }}
  .fsm-node.fault {{
    background: rgba(239,68,68,0.25);
    border-color: var(--fail);
    color: #fecaca;
    font-weight: 700;
    box-shadow: 0 0 10px rgba(239,68,68,0.45);
  }}
  .interlocks {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 5px;
  }}
  .il-item {{
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 11px;
    padding: 4px 7px;
    background: #0f1622;
    border: 1px solid #1e2b3f;
    border-radius: 5px;
  }}
  .dot {{ width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }}
  .dot.ok {{ background: var(--pass); box-shadow: 0 0 6px var(--pass); }}
  .dot.err {{ background: var(--fail); box-shadow: 0 0 8px var(--fail); }}
  .events {{
    flex: 1;
    overflow-y: auto;
    background: #0d131d;
    border: 1px solid #1e2b3f;
    border-radius: 5px;
    padding: 6px 8px;
    font-size: 11px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }}
  .ev {{ padding: 2px 0; border-bottom: 1px dashed #1b2638; display: flex; gap: 6px; }}
  .ev.error {{ color: #fca5a5; }}
  .ev.future {{ opacity: 0.32; }}
  .ev-t {{ color: var(--accent); min-width: 52px; }}
  .overlay-hud {{
    position: absolute;
    left: 10px;
    bottom: 10px;
    background: rgba(11,16,24,0.82);
    border: 1px solid #263750;
    border-radius: 6px;
    padding: 7px 10px;
    font-size: 11px;
    line-height: 1.5;
    pointer-events: none;
  }}
  .kpi-strip {{
    display: flex;
    gap: 10px;
    flex-wrap: wrap;
    font-size: 11px;
  }}
  .kpi-strip b {{ color: var(--text); }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>TexSys · GB300 NVL72 计算托盘热插拔多物理场仿真</h1>
    <span id="status-badge" class="pill">--</span>
    <span id="wave-pill" class="pill">波速 -- m/s</span>
  </div>
  <div class="controls">
    <select id="scenario-select"></select>
    <button id="btn-play" class="primary">▶ 播放</button>
    <button data-speed="0.05" class="spd">0.05x 水锤慢放</button>
    <button data-speed="0.25" class="spd">0.25x</button>
    <button data-speed="1.0" class="spd active">1x 实时</button>
    <button id="btn-jump-ext">跳至拔出水锤</button>
    <button id="btn-jump-ins">跳至推入盲插</button>
  </div>
</header>
<div class="timeline-bar">
  <span class="time-readout" id="time-readout">t = 0.000 s (0 / 0)</span>
  <input type="range" id="scrubber" min="0" max="100" value="0" />
  <span id="fast-badge" class="pill" style="display:none;color:#fbbf24;border-color:#f59e0b;">⚡ MOC 水锤高频窗</span>
</div>
<div class="desc-bar">
  <div id="scenario-desc">--</div>
  <div class="kpi-strip" id="kpi-strip"></div>
</div>
<main>
  <section class="card" id="card-3d">
    <div class="card-hdr">
      <span>3D 机柜 · 18 层计算托盘 + 竖直分液歧管水锤波</span>
      <span class="sub">左键拖拽旋转 · 滚轮缩放</span>
    </div>
    <div class="card-body">
      <canvas id="canvas-3d"></canvas>
      <div class="overlay-hud" id="hud-3d"></div>
    </div>
  </section>
  <section class="card" id="card-wave">
    <div class="card-hdr">
      <span>2D 竖直歧管压力波剖面 P(z) &amp; BMQC 行程</span>
      <span class="sub">供液(蓝/红) · 回液(绿/紫)</span>
    </div>
    <div class="card-body">
      <canvas id="canvas-wave"></canvas>
    </div>
  </section>
  <section class="card" id="card-fsm">
    <div class="card-hdr">
      <span>运维 SOP · 托盘状态机 (FSM) &amp; 安全联锁</span>
      <span class="sub" id="fsm-target-lbl">Tray-09</span>
    </div>
    <div class="card-body">
      <div class="fsm-wrap">
        <div class="fsm-nodes" id="fsm-nodes"></div>
        <div class="interlocks" id="interlocks"></div>
        <div class="events" id="event-log"></div>
      </div>
    </div>
  </section>
  <section class="card" id="card-charts">
    <div class="card-hdr">
      <span>多物理场同步时域曲线 (水锤压力 · 歧管压差/CDU泵速 · GPU结温 · 支路流量)</span>
      <span class="sub">点击曲线可跳转时间点</span>
    </div>
    <div class="card-body">
      <canvas id="canvas-charts"></canvas>
    </div>
  </section>
</main>
<script>
const DATA = {data_json};

let scIdx = 0;
let frameIdx = 0;
let playing = false;
let speed = 1.0;
let lastRaf = 0;
let simTimeAcc = 0;

// 3D Orbit camera
let yaw = -0.62, pitch = 0.24, zoom = 1.05;
let dragging = false, lastX = 0, lastY = 0;

const FSM_STATES = [
  "ONLINE", "DRAINING", "QUIESCED", "EXTRACTING",
  "EXTRACTED", "INSERTING", "LEAK_CHECK", "RAMPING",
  "EMERGENCY_TRIP", "FAULT_LOCKOUT"
];

const sel = document.getElementById("scenario-select");
DATA.scenarios.forEach((s, i) => {{
  const opt = document.createElement("option");
  opt.value = i;
  opt.textContent = `${{s.name}} [${{s.status.toUpperCase()}}]`;
  sel.appendChild(opt);
}});

const scrubber = document.getElementById("scrubber");
const btnPlay = document.getElementById("btn-play");

function curSc() {{ return DATA.scenarios[scIdx]; }}
function curFrame() {{ return curSc().frames[frameIdx]; }}

function turboColor(t) {{
  const x = Math.max(0, Math.min(1, t));
  const r = Math.round(255 * Math.min(1, Math.max(0, 1.5 - Math.abs(4 * x - 3))));
  const g = Math.round(255 * Math.min(1, Math.max(0, 1.5 - Math.abs(4 * x - 2))));
  const b = Math.round(255 * Math.min(1, Math.max(0, 1.5 - Math.abs(4 * x - 1))));
  return `rgb(${{r}},${{g}},${{b}})`;
}}

function tempColor(tj) {{
  const x = Math.max(0, Math.min(1, (tj - 28) / (85 - 28)));
  if (x < 0.5) {{
    const k = x * 2;
    return `rgb(${{Math.round(35 + 45*k)}},${{Math.round(130 + 70*k)}},${{Math.round(215 - 80*k)}})`;
  }} else {{
    const k = (x - 0.5) * 2;
    return `rgb(${{Math.round(80 + 170*k)}},${{Math.round(200 - 140*k)}},${{Math.round(135 - 105*k)}})`;
  }}
}}

function initScenario(idx) {{
  scIdx = idx;
  frameIdx = 0;
  playing = false;
  btnPlay.textContent = "▶ 播放";
  const sc = curSc();
  scrubber.max = sc.frames.length - 1;
  scrubber.value = 0;
  simTimeAcc = sc.frames[0].t_s;

  const badge = document.getElementById("status-badge");
  badge.textContent = sc.status === "pass" ? "PASS · 签核通过" : "FAIL · 工程越限/联锁触发";
  badge.className = "pill " + sc.status;
  document.getElementById("wave-pill").textContent = `波速 c = ${{sc.wave_speed_m_s}} m/s · Δt_MOC = ${{sc.dt_moc_ms}} ms`;
  document.getElementById("scenario-desc").textContent = sc.description;

  const c = sc.checks;
  document.getElementById("kpi-strip").innerHTML = `
    <span>水锤峰值: <b style="color:${{c.water_hammer_pressure.pass?'#22c55e':'#ef4444'}}">${{c.water_hammer_pressure.value}} kPa</b></span>
    <span>最低回压: <b>${{c.min_return_pressure_cavitation.value}} kPa</b></span>
    <span>邻近Tj: <b>${{c.neighbor_gpu_max_tj.value}}°C</b></span>
    <span>CDU波动: <b style="color:${{c.cdu_dp_oscillation.pass?'#22c55e':'#ef4444'}}">${{c.cdu_dp_oscillation.value}} kPa</b></span>
  `;

  const fsmBox = document.getElementById("fsm-nodes");
  fsmBox.innerHTML = "";
  FSM_STATES.forEach(st => {{
    const d = document.createElement("div");
    d.className = "fsm-node";
    d.id = "fsm-" + st;
    d.textContent = st;
    fsmBox.appendChild(d);
  }});
  renderAll();
}}

// 3D Projection helper
function project3D(x, y, z, w, h) {{
  // Center rack around (0.3, 0.53, 1.25)
  const cx = x - 0.30, cy = y - 0.45, cz = z - 1.25;
  const cosY = Math.cos(yaw), sinY = Math.sin(yaw);
  const x1 = cx * cosY - cy * sinY;
  const y1 = cx * sinY + cy * cosY;
  const cosP = Math.cos(pitch), sinP = Math.sin(pitch);
  const y2 = y1 * cosP - cz * sinP;
  const z2 = y1 * sinP + cz * cosP;
  const scale = Math.min(w, h) * 0.34 * zoom;
  const persp = 4.2 / (4.2 + y2);
  return {{
    sx: w * 0.50 + x1 * scale * persp,
    sy: h * 0.52 - z2 * scale * persp,
    depth: y2
  }};
}}

function drawBox3D(ctx, x0, y0, z0, dx, dy, dz, w, h, fill, stroke, alpha=0.92) {{
  const pts = [
    [x0,y0,z0],[x0+dx,y0,z0],[x0+dx,y0+dy,z0],[x0,y0+dy,z0],
    [x0,y0,z0+dz],[x0+dx,y0,z0+dz],[x0+dx,y0+dy,z0+dz],[x0,y0+dy,z0+dz]
  ].map(p => project3D(p[0], p[1], p[2], w, h));
  const faces = [
    [0,1,2,3], [4,5,6,7], [0,1,5,4], [2,3,7,6], [0,3,7,4], [1,2,6,5]
  ];
  faces.sort((a,b) => {{
    const da = a.reduce((s,i)=>s+pts[i].depth,0);
    const db = b.reduce((s,i)=>s+pts[i].depth,0);
    return db - da;
  }});
  ctx.save();
  ctx.globalAlpha = alpha;
  for (const f of faces) {{
    ctx.beginPath();
    ctx.moveTo(pts[f[0]].sx, pts[f[0]].sy);
    for (let k=1;k<4;k++) ctx.lineTo(pts[f[k]].sx, pts[f[k]].sy);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    if (stroke) {{ ctx.strokeStyle = stroke; ctx.lineWidth = 0.7; ctx.stroke(); }}
  }}
  ctx.restore();
}}

function render3D() {{
  const canvas = document.getElementById("canvas-3d");
  const rect = canvas.getBoundingClientRect();
  canvas.width = rect.width * devicePixelRatio;
  canvas.height = rect.height * devicePixelRatio;
  const ctx = canvas.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const w = rect.width, h = rect.height;
  ctx.clearRect(0, 0, w, h);

  const sc = curSc();
  const f = curFrame();
  const rk = DATA.rack;
  const man = rk.manifold;
  const trays = DATA.pex.trays;
  const targetSet = new Set(sc.target_trays);

  // Draw rack wireframe cage
  drawBox3D(ctx, 0, 0, 0, rk.width_m, rk.depth_m, rk.height_m, w, h, "rgba(30,45,66,0.12)", "rgba(100,135,180,0.45)", 0.7);

  // Draw 9 NVSwitch trays in the middle (static blue-grey)
  const uH = rk.u_height_m, baseZ = rk.base_z_m;
  for (let i = 0; i < 9; i++) {{
    const zc = baseZ + (rk.nvswitch_u_start + i - 0.5) * uH;
    drawBox3D(ctx, 0.03, 0.04, zc - 0.019, 0.54, 0.84, 0.038, w, h, "#1e293b", "#334155", 0.75);
  }}

  // Draw 18 Compute Trays (back to front by z/slide)
  trays.forEach((tr, idx) => {{
    const slide = f.tray_slide_m[idx];
    const tj = f.tray_tj_c[idx];
    const isTarget = targetSet.has(tr.index);
    const fill = isTarget
      ? (f.interlocks.leak_detected || f.tray_state[idx] === "EMERGENCY_TRIP" ? "#ef4444" : "#f59e0b")
      : tempColor(tj);
    const stroke = isTarget ? "#fff7ed" : "#0f172a";
    drawBox3D(ctx, 0.03, 0.04 - slide, tr.z_center_m - 0.020, 0.54, 0.86, 0.040, w, h, fill, stroke, isTarget ? 0.96 : 0.86);

    // Draw BMQC coupler dot at rear of tray
    const qDot = project3D(0.51, 0.92 - Math.min(slide, 0.08), tr.z_center_m, w, h);
    ctx.beginPath();
    ctx.arc(qDot.sx, qDot.sy, isTarget ? 4.2 : 2.2, 0, Math.PI * 2);
    ctx.fillStyle = f.tray_valve_open[idx] > 0.5 ? "#38bdf8" : "#ef4444";
    ctx.fill();
  }});

  // Draw 22-segment Supply & Return Vertical Manifolds colored by live pressure!
  const nNodes = DATA.pex.manifold.nodes;
  const dz = DATA.pex.manifold.dz_m;
  for (let s = 0; s < nNodes - 1; s++) {{
    const z0 = man.bottom_z_m + s * dz;
    const ps = f.manifold_p_sup_kpa[s];
    const pr = f.manifold_p_ret_kpa[s];
    const psNorm = (ps - 140) / (DATA.limits.max_pressure_kpa_g - 140);
    const prNorm = (pr - 40) / (260 - 40);
    drawBox3D(ctx, man.supply_x_m - 0.022, man.y_m - 0.022, z0, 0.044, 0.044, dz, w, h, turboColor(psNorm), "rgba(0,0,0,0.25)", 0.95);
    drawBox3D(ctx, man.return_x_m - 0.022, man.y_m - 0.022, z0, 0.044, 0.044, dz, w, h, turboColor(prNorm), "rgba(0,0,0,0.25)", 0.92);
  }}

  // Leak alarm halo
  if (f.interlocks.leak_detected) {{
    const t9 = trays[8];
    const lp = project3D(0.51, 0.94, t9.z_center_m, w, h);
    ctx.beginPath();
    ctx.arc(lp.sx, lp.sy, 14 + 4 * Math.sin(Date.now() * 0.015), 0, Math.PI * 2);
    ctx.strokeStyle = "#ef4444";
    ctx.lineWidth = 2.5;
    ctx.stroke();
  }}

  // HUD
  const tIdx = sc.target_trays[0] - 1;
  document.getElementById("hud-3d").innerHTML = `
    <div><b>目标托盘:</b> Tray-${{String(sc.target_trays[0]).padStart(2,'0')}} (${{f.target_state}})</div>
    <div><b>滑轨位移:</b> ${{(f.tray_slide_m[tIdx]*1000).toFixed(1)}} mm · <b>BMQC 开度:</b> ${{(f.tray_valve_open[tIdx]*100).toFixed(0)}}%</div>
    <div><b>UQD 瞬时峰值:</b> ${{f.uqd_peak_p_kpa.toFixed(1)}} kPa(g) · <b>歧管 ΔP:</b> ${{f.manifold_dp_kpa.toFixed(1)}} kPa</div>
    <div><b>CDU 泵速:</b> ${{f.cdu_pump_speed_pct.toFixed(1)}}% · <b>机柜总流量:</b> ${{f.total_flow_lpm.toFixed(1)}} L/min</div>
  `;
}}

function renderWaveProfile() {{
  const canvas = document.getElementById("canvas-wave");
  const rect = canvas.getBoundingClientRect();
  canvas.width = rect.width * devicePixelRatio;
  canvas.height = rect.height * devicePixelRatio;
  const ctx = canvas.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const w = rect.width, h = rect.height;
  ctx.clearRect(0, 0, w, h);

  const f = curFrame();
  const pad = {{ l: 48, r: 18, t: 22, b: 36 }};
  const pw = w - pad.l - pad.r, ph = h - pad.t - pad.b;
  const pMin = 0, pMax = Math.max(480, Math.ceil(curSc().checks.water_hammer_pressure.value / 50) * 50 + 40);

  // Grid
  ctx.strokeStyle = "#1f2e45";
  ctx.lineWidth = 1;
  for (let p = 0; p <= pMax; p += 100) {{
    const x = pad.l + ((p - pMin) / (pMax - pMin)) * pw;
    ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + ph); ctx.stroke();
    ctx.fillStyle = "#8fa3bf"; ctx.font = "10px monospace";
    ctx.fillText(p + "", x - 10, pad.t + ph + 14);
  }}
  ctx.fillStyle = "#8fa3bf"; ctx.font = "10px sans-serif";
  ctx.fillText("压力 kPa(g) →", pad.l + pw * 0.4, h - 6);
  ctx.fillText("2.35m (顶)", 4, pad.t + 8);
  ctx.fillText("0.15m (底)", 4, pad.t + ph);

  // Limit line 450 kPa
  const xLim = pad.l + ((DATA.limits.max_pressure_kpa_g - pMin) / (pMax - pMin)) * pw;
  ctx.strokeStyle = "rgba(239,68,68,0.8)";
  ctx.setLineDash([4, 4]);
  ctx.beginPath(); ctx.moveTo(xLim, pad.t); ctx.lineTo(xLim, pad.t + ph); ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = "#fca5a5"; ctx.fillText("450 kPa 限值", xLim - 52, pad.t + 12);

  // Plot Supply & Return P(z)
  const n = f.manifold_p_sup_kpa.length;
  function drawCurve(arr, color) {{
    ctx.beginPath();
    arr.forEach((p, i) => {{
      const x = pad.l + ((p - pMin) / (pMax - pMin)) * pw;
      const y = pad.t + ph * (1 - i / (n - 1));
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }});
    ctx.strokeStyle = color;
    ctx.lineWidth = 2.4;
    ctx.stroke();
  }}
  drawCurve(f.manifold_p_sup_kpa, "#38bdf8");
  drawCurve(f.manifold_p_ret_kpa, "#a78bfa");

  // Highlight UQD peak surge point at target tray Z
  const tIdx = curSc().target_trays[0] - 1;
  const nodeI = DATA.pex.trays[tIdx].manifold_node_idx;
  const yT = pad.t + ph * (1 - nodeI / (n - 1));
  const xUqd = pad.l + ((f.uqd_peak_p_kpa - pMin) / (pMax - pMin)) * pw;
  ctx.beginPath(); ctx.arc(xUqd, yT, 5, 0, Math.PI * 2);
  ctx.fillStyle = f.uqd_peak_p_kpa > DATA.limits.max_pressure_kpa_g ? "#ef4444" : "#fbbf24";
  ctx.fill();
  ctx.fillStyle = "#fde68a"; ctx.font = "10px monospace";
  ctx.fillText(`BMQC: ${{f.uqd_peak_p_kpa.toFixed(0)}} kPa`, Math.min(w - 95, xUqd + 7), yT + 3);
}}

function renderFsmAndInterlocks() {{
  const sc = curSc();
  const f = curFrame();
  document.getElementById("fsm-target-lbl").textContent = `${{f.target_tray_id.toUpperCase()}} · ${{f.target_state}}`;
  FSM_STATES.forEach(st => {{
    const el = document.getElementById("fsm-" + st);
    el.className = "fsm-node";
    if (f.target_state === st) {{
      el.classList.add(st.includes("TRIP") || st.includes("FAULT") ? "fault" : "active");
    }}
  }});

  const il = f.interlocks;
  const items = [
    ["Drain 安全确认", il.drain_verified],
    ["机械手柄解锁许可", il.latch_permitted],
    ["漏液检测绳", !il.leak_detected],
    ["水锤超压保护", !il.overpressure_alarm],
    ["回液防气蚀保护", !il.cavitation_alarm],
    ["GPU 过温保护", !il.overtemp_alarm],
  ];
  document.getElementById("interlocks").innerHTML = items.map(([label, ok]) =>
    `<div class="il-item"><span class="dot ${{ok?'ok':'err'}}"></span><span>${{label}}</span></div>`
  ).join("");

  const evLog = document.getElementById("event-log");
  evLog.innerHTML = sc.events.map(e => {{
    const future = e.t_s > f.t_s + 1e-4;
    return `<div class="ev ${{e.severity==='error'?'error':''}} ${{future?'future':''}}">
      <span class="ev-t">${{e.t_s.toFixed(2)}}s</span><span>${{e.message}}</span>
    </div>`;
  }}).join("");
}}

function renderCharts() {{
  const canvas = document.getElementById("canvas-charts");
  const rect = canvas.getBoundingClientRect();
  canvas.width = rect.width * devicePixelRatio;
  canvas.height = rect.height * devicePixelRatio;
  const ctx = canvas.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const w = rect.width, h = rect.height;
  ctx.clearRect(0, 0, w, h);

  const sc = curSc();
  const frames = sc.frames;
  const tMax = frames[frames.length - 1].t_s;
  const curT = frames[frameIdx].t_s;

  const plots = [
    {{
      title: "水锤峰值压力 P_uqd (kPa)",
      series: [{{ vals: frames.map(x => x.uqd_peak_p_kpa), color: "#38bdf8" }}],
      min: 100, max: Math.max(480, Math.ceil(sc.checks.water_hammer_pressure.value / 50) * 50 + 30),
      limit: DATA.limits.max_pressure_kpa_g
    }},
    {{
      title: "歧管压差 ΔP (kPa) & CDU 泵速 (%)",
      series: [
        {{ vals: frames.map(x => x.manifold_dp_kpa), color: "#a78bfa" }},
        {{ vals: frames.map(x => x.cdu_pump_speed_pct), color: "#34d399" }}
      ],
      min: 30, max: 160, limit: 105
    }},
    {{
      title: "GPU 结温 Tj (°C): 目标(橙) / 邻近(青)",
      series: [
        {{ vals: frames.map(x => x.target_tj_c), color: "#fb923c" }},
        {{ vals: frames.map(x => x.neighbor_tj_c), color: "#22d3ee" }}
      ],
      min: 20, max: 90, limit: DATA.limits.max_neighbor_gpu_tj_c
    }},
    {{
      title: "支路流量 (L/min): 目标(橙) / 邻近(绿)",
      series: [
        {{ vals: frames.map(x => x.tray_flow_lpm[sc.target_trays[0]-1]), color: "#fb923c" }},
        {{ vals: frames.map(x => x.neighbor_flow_lpm), color: "#4ade80" }}
      ],
      min: 0, max: 11, limit: null
    }}
  ];

  const cols = 2, rows = 2;
  const cw = w / cols, ch = h / rows;
  plots.forEach((pl, idx) => {{
    const gx = (idx % 2) * cw, gy = Math.floor(idx / 2) * ch;
    const pad = {{ l: 38, r: 12, t: 22, b: 18 }};
    const pw = cw - pad.l - pad.r, ph = ch - pad.t - pad.b;

    ctx.strokeStyle = "#1e2c42";
    ctx.strokeRect(gx + pad.l, gy + pad.t, pw, ph);
    ctx.fillStyle = "#cbd5e1"; ctx.font = "11px sans-serif";
    ctx.fillText(pl.title, gx + pad.l, gy + 15);
    ctx.fillStyle = "#64748b"; ctx.font = "9px monospace";
    ctx.fillText(pl.max.toFixed(0), gx + 6, gy + pad.t + 8);
    ctx.fillText(pl.min.toFixed(0), gx + 10, gy + pad.t + ph);

    if (pl.limit !== null) {{
      const yl = gy + pad.t + ph * (1 - (pl.limit - pl.min) / (pl.max - pl.min));
      ctx.strokeStyle = "rgba(239,68,68,0.65)";
      ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(gx + pad.l, yl); ctx.lineTo(gx + pad.l + pw, yl); ctx.stroke();
      ctx.setLineDash([]);
    }}

    pl.series.forEach(sr => {{
      ctx.beginPath();
      frames.forEach((fr, fi) => {{
        const x = gx + pad.l + (fr.t_s / tMax) * pw;
        const y = gy + pad.t + ph * (1 - Math.max(0, Math.min(1, (sr.vals[fi] - pl.min) / (pl.max - pl.min))));
        if (fi === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }});
      ctx.strokeStyle = sr.color;
      ctx.lineWidth = 1.8;
      ctx.stroke();
    }});

    // Live playhead
    const xp = gx + pad.l + (curT / tMax) * pw;
    ctx.strokeStyle = "#facc15";
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(xp, gy + pad.t); ctx.lineTo(xp, gy + pad.t + ph); ctx.stroke();
  }});
}}

function renderAll() {{
  const sc = curSc();
  const f = curFrame();
  scrubber.value = frameIdx;
  document.getElementById("time-readout").textContent =
    `t = ${{f.t_s.toFixed(3)}} s (${{frameIdx + 1}} / ${{sc.frames.length}})`;
  document.getElementById("fast-badge").style.display = f.fast_window ? "inline-block" : "none";
  render3D();
  renderWaveProfile();
  renderFsmAndInterlocks();
  renderCharts();
}}

function tick(now) {{
  if (playing) {{
    const dtReal = Math.min(0.05, (now - lastRaf) / 1000);
    const sc = curSc();
    simTimeAcc += dtReal * speed;
    const tMax = sc.frames[sc.frames.length - 1].t_s;
    if (simTimeAcc >= tMax) {{ simTimeAcc = 0; frameIdx = 0; }}
    while (frameIdx + 1 < sc.frames.length && sc.frames[frameIdx + 1].t_s <= simTimeAcc) {{
      frameIdx++;
    }}
    renderAll();
  }}
  lastRaf = now;
  requestAnimationFrame(tick);
}}

// Events
sel.addEventListener("change", e => initScenario(Number(e.target.value)));
scrubber.addEventListener("input", e => {{
  frameIdx = Number(e.target.value);
  simTimeAcc = curFrame().t_s;
  renderAll();
}});
btnPlay.addEventListener("click", () => {{
  playing = !playing;
  btnPlay.textContent = playing ? "⏸ 暂停" : "▶ 播放";
  lastRaf = performance.now();
}});
document.querySelectorAll(".spd").forEach(btn => {{
  btn.addEventListener("click", () => {{
    speed = Number(btn.dataset.speed);
    document.querySelectorAll(".spd").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
  }});
}});
function jumpToTime(targetS) {{
  const frames = curSc().frames;
  let best = 0;
  for (let i = 0; i < frames.length; i++) {{
    if (Math.abs(frames[i].t_s - targetS) < Math.abs(frames[best].t_s - targetS)) best = i;
  }}
  frameIdx = best;
  simTimeAcc = frames[best].t_s;
  renderAll();
}}
document.getElementById("btn-jump-ext").addEventListener("click", () => jumpToTime(3.50));
document.getElementById("btn-jump-ins").addEventListener("click", () => jumpToTime(9.45));

// 3D Orbit mouse
const c3d = document.getElementById("canvas-3d");
c3d.addEventListener("mousedown", e => {{ dragging = true; lastX = e.clientX; lastY = e.clientY; }});
window.addEventListener("mouseup", () => dragging = false);
window.addEventListener("mousemove", e => {{
  if (!dragging) return;
  yaw += (e.clientX - lastX) * 0.008;
  pitch = Math.max(-0.8, Math.min(0.8, pitch + (e.clientY - lastY) * 0.008));
  lastX = e.clientX; lastY = e.clientY;
  render3D();
}});
c3d.addEventListener("wheel", e => {{
  e.preventDefault();
  zoom = Math.max(0.6, Math.min(2.2, zoom - e.deltaY * 0.001));
  render3D();
}}, {{ passive: false }});

window.addEventListener("resize", renderAll);
initScenario(0);
requestAnimationFrame(tick);
</script>
</body>
</html>
"""
  out_path.parent.mkdir(parents=True, exist_ok=True)
  out_path.write_text(html, encoding="utf-8")
  return out_path
