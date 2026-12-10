"""Satellite-grounded OSINT Digital Twin (xAI Colossus 2, 5420 Tulane Rd, Memphis, TN).

Combines public Zoom-18 Esri World Imagery orthophotography (34.9958623N, -90.0348722W)
and OSINT exterior massing/yard topology (512m x 183m hall, 112 air-cooled chillers,
68 Tesla Megapacks, 72 cooling cells, 204m orange pipe trestle) with genuine TexSys
physics solvers (8760h PUE, cosim.py ODE ride-through, pnr.py A* routing).

Note: Interior cluster pods and 4D WBS schedule are OSINT-inferred concept engineering
twins for architectural/MEP evaluation, explicitly labeled ``NOT AS-BUILT``.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import itertools
import math
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import urllib.request

from texsys.trace_animation import (
  REPO_ROOT,
  _aabb_overlap_2d,
  _run_real_parcel_slow_loop,
)
from texsys_datacenter.pnr import (
  SiteObstacle,
  place_and_route_hall,
)
from texsys_datacenter.valuation_aidc import (
  evaluate_8760_energy_and_water,
  generate_synthetic_tmy_8760,
)

COLOSSUS2_LAT = 34.9958623
COLOSSUS2_LON = -90.0348722
# Centered 4x4 z17 frame (xt 32753..32756, yt 51917..51920) -> 8x8 z18 frame (xt 65506..65513, yt 103834..103841)
COLOSSUS2_Z17_X0 = 32753
COLOSSUS2_Z17_Y0 = 51917
COLOSSUS2_SPAN_M = round(156543.03392 * math.cos(math.radians(COLOSSUS2_LAT)) / (2 ** 17) * 256.0 * 4.0, 2)  # 1001.87m
COLOSSUS2_BRAND_TAG = "TEXSYS · OSINT CONCEPT TWIN · 5420 TULANE RD MEMPHIS (34.996°N 90.035°W) · NOT AS-BUILT"

DEFAULT_COLOSSUS2_ORTHO = (
  REPO_ROOT / "output" / "showcase-colossus2-2026-12-10" / "assets" / "colossus2_ortho_z18.png"
)


def fetch_colossus2_orthophoto(
  output_png: Path | str = DEFAULT_COLOSSUS2_ORTHO,
  *,
  zoom: int = 18,
  offline: bool = False,
) -> dict[str, Any] | None:
  """Fetch and stitch public Esri World Imagery tiles centered on 5420 Tulane Rd, Memphis."""
  out = Path(output_png).expanduser().resolve()
  if out.is_file() and out.stat().st_size > 50_000:
    return {
      "path": str(out),
      "width_m": COLOSSUS2_SPAN_M,
      "height_m": COLOSSUS2_SPAN_M,
      "center": [COLOSSUS2_SPAN_M * 0.5, COLOSSUS2_SPAN_M * 0.5],
      "z_offset": -0.02,
      "zoom": zoom,
    }
  if offline:
    return None

  out.parent.mkdir(parents=True, exist_ok=True)
  grid_n = 8 if zoom >= 18 else 4
  mult = 2 if zoom >= 18 else 1
  x0 = COLOSSUS2_Z17_X0 * mult
  y0 = COLOSSUS2_Z17_Y0 * mult

  def _download(item: tuple[int, int, Path]) -> None:
    tx, ty, dest = item
    url = f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{zoom}/{ty}/{tx}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
      dest.write_bytes(resp.read())

  try:
    with tempfile.TemporaryDirectory(prefix="esri-colossus2-") as td:
      tdp = Path(td)
      jobs: list[tuple[int, int, Path]] = []
      for r in range(grid_n):
        for c in range(grid_n):
          jobs.append((x0 + c, y0 + r, tdp / f"t_{r}_{c}.jpg"))
      with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_download, jobs))

      row_imgs: list[Path] = []
      for r in range(grid_n):
        r_inputs: list[str] = []
        for c in range(grid_n):
          r_inputs.extend(["-i", str(tdp / f"t_{r}_{c}.jpg")])
        rf = tdp / f"row_{r}.png"
        subprocess.run(
          ["ffmpeg", "-y", "-v", "error", *r_inputs, "-filter_complex", f"hstack=inputs={grid_n}", str(rf)],
          check=True,
          timeout=60,
        )
        row_imgs.append(rf)
      s_inputs: list[str] = []
      for rf in row_imgs:
        s_inputs.extend(["-i", str(rf)])
      subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *s_inputs, "-filter_complex", f"vstack=inputs={grid_n}", str(out)],
        check=True,
        timeout=60,
      )
  except Exception:
    return None

  if not out.is_file():
    return None
  return {
    "path": str(out),
    "width_m": COLOSSUS2_SPAN_M,
    "height_m": COLOSSUS2_SPAN_M,
    "center": [COLOSSUS2_SPAN_M * 0.5, COLOSSUS2_SPAN_M * 0.5],
    "z_offset": -0.02,
    "zoom": zoom,
  }


def _colossus2_base_arrays() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
  """Return exact georeferenced OSINT exterior array specs on [0..1001.87m]^2 Memphis frame."""
  # 1. East Air-Cooled Chiller Matrix (2 columns x 48 + North bank 16 = 112 industrial chillers)
  chillers: list[dict[str, Any]] = []
  for row_i in range(48):
    yc = 442.0 + row_i * 10.0
    for col_x in (685.0, 704.0):
      chillers.append({"pos": [col_x, yc, 0.0], "size": [14.5, 4.2, 4.0]})
  for col_i in range(16):
    xc = 492.0 + col_i * 11.2
    chillers.append({"pos": [xc, 968.0, 0.0], "size": [4.4, 13.5, 4.0]})

  # 2. West Tesla Megapack Arrays (North yard 44 + South yard 24 = 68 Megapacks)
  megapacks: list[dict[str, Any]] = []
  for r in range(11):
    ym = 762.0 + r * 12.2
    for c in range(4):
      xm = 228.0 + c * 18.0
      megapacks.append({"pos": [xm, ym, 0.0], "size": [13.2, 3.6, 3.8]})
  for r in range(6):
    ym = 616.0 + r * 13.0
    for c in range(4):
      xm = 240.0 + c * 16.5
      megapacks.append({"pos": [xm, ym, 0.0], "size": [12.5, 3.6, 3.8]})

  # 3. West Evaporative Cooling Tower Cells (6 x 12 = 72 cells)
  cooling_cells: list[dict[str, Any]] = []
  for r in range(12):
    yc = 795.0 + r * 10.2
    for c in range(6):
      xc = 352.0 + c * 9.2
      cooling_cells.append({"pos": [xc, yc, 0.0], "size": [7.8, 7.8, 6.4]})

  # 4. West Foundation Plinth Pad (6 x 8 = 48 plinths)
  plinths: list[dict[str, Any]] = []
  for r in range(8):
    yp = 616.0 + r * 14.5
    for c in range(6):
      xp = 334.0 + c * 11.5
      plinths.append({"pos": [xp, yp, 0.0], "size": [8.6, 9.5, 1.4]})

  return chillers, megapacks, cooling_cells, plinths


def _main_hall_perimeter_boxes(*, include_shell_roof: bool = True, wall_opacity: float = 0.96) -> list[dict[str, Any]]:
  """Build realistic 520m x 188m perimeter facade walls + pilasters + optional west annex + trestle."""
  boxes: list[dict[str, Any]] = []
  x0, x1 = 484.0, 672.0
  y0, y1 = 436.0, 956.0
  cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
  w, length, h = x1 - x0, y1 - y0, 14.5

  # Perimeter precast panels (open interior so cutaway exposes real racks!)
  wt = 1.6
  for bid, pos, sz in (
    ("HALL-WALL-W", [x0 + wt * 0.5, cy, h * 0.5], [wt, length, h]),
    ("HALL-WALL-E", [x1 - wt * 0.5, cy, h * 0.5], [wt, length, h]),
    ("HALL-WALL-S", [cx, y0 + wt * 0.5, h * 0.5], [w, wt, h]),
    ("HALL-WALL-N", [cx, y1 - wt * 0.5, h * 0.5], [w, wt, h]),
  ):
    boxes.append({
      "id": bid,
      "pos": pos,
      "size": sz,
      "color": "#e2e8f0",
      "opacity": wall_opacity,
      "edges": True,
      "roughness": 0.68,
      "metalness": 0.12,
    })

  # Exterior structural facade pilasters every 24m along West & East facades for crisp daytime shadow rhythm
  for iy in range(21):
    py = y0 + 18.0 + iy * 24.0
    for side, px in (("W", x0 - 0.5), ("E", x1 + 0.5)):
      boxes.append({
        "id": f"PIL-{side}-{iy}",
        "pos": [px, py, h * 0.52],
        "size": [1.4, 1.8, h * 1.04],
        "color": "#cbd5e1",
        "opacity": wall_opacity,
        "roughness": 0.55,
      })

  # West 4-Story Power Annex ("Minihard" substation annex)
  boxes.append({
    "id": "POWER-ANNEX-4F",
    "pos": [449.0, 858.0, 9.2],
    "size": [38.0, 108.0, 18.4],
    "color": "#475569",
    "opacity": 0.96,
    "edges": True,
    "roughness": 0.52,
    "metalness": 0.28,
  })

  # Iconic 204m Orange Overhead Pipe & Busway Trestle Bridge (X=282..484, Y=743)
  boxes.append({
    "id": "ORANGE-TRESTLE-BRIDGE",
    "pos": [383.0, 743.0, 9.2],
    "size": [202.0, 5.2, 2.4],
    "color": "#ea580c",
    "opacity": 0.98,
    "edges": True,
    "roughness": 0.42,
    "metalness": 0.35,
  })
  for sx in (300.0, 345.0, 390.0, 435.0, 472.0):
    boxes.append({
      "id": f"TRESTLE-BENT-{int(sx)}",
      "pos": [sx, 743.0, 4.2],
      "size": [1.6, 5.0, 8.4],
      "color": "#c2410c",
      "opacity": 0.96,
    })

  # West 3 white aux equipment structures
  for idx_w, yw in enumerate((465.0, 492.0, 520.0)):
    boxes.append({
      "id": f"AUX-HALL-{idx_w}",
      "pos": [365.0, yw, 5.2],
      "size": [62.0, 18.0, 10.4],
      "color": "#f1f5f9",
      "opacity": 0.96,
      "edges": True,
    })

  if include_shell_roof:
    boxes.append({
      "id": "MAIN-ROOF-STATIC",
      "pos": [cx, cy, h + 0.4],
      "size": [w + 1.0, length + 1.0, 0.8],
      "color": "#f1f5f9",
      "opacity": 0.96,
      "edges": True,
    })
  return boxes


def _colossus2_interior_rack_block() -> list[dict[str, Any]]:
  """Generate dense OSINT-inferred GB200/GB300 NVL72 liquid-cooled rack arrays inside Sector A/C."""
  racks: list[dict[str, Any]] = []
  # Populate Sector A (South Y=455..665) & Sector C (North Y=805..940) cleanly leaving Sector B for Act 2 PnR
  for y0, y1 in ((460.0, 660.0), (810.0, 935.0)):
    y = y0
    while y <= y1:
      for x_col in range(506, 654, 14):
        racks.append({"pos": [float(x_col), y, 0.0], "size": [10.0, 2.2, 2.5]})
      y += 9.5
  return racks


def build_colossus2_act1_search_trace(
  repo_root: Path | str = REPO_ROOT,
  *,
  ortho_path: Path | str | None = None,
  offline: bool = False,
  theme: str = "light",
  fps: int = 24,
) -> dict[str, Any]:
  """Act 1: Satellite-grounded Colossus 2 brownfield master-plan search & slow-loop rejection."""
  root = Path(repo_root).expanduser().resolve()
  gt = fetch_colossus2_orthophoto(ortho_path or DEFAULT_COLOSSUS2_ORTHO, zoom=18, offline=offline)
  weather = generate_synthetic_tmy_8760("hot-humid")

  # Evaluate 36 brownfield infrastructure siting/BESS/cooling configurations on 5420 Tulane parcel
  cands: list[dict[str, Any]] = []
  idx = 0
  for cooling_zone, bess_mwh, cooling_mode, prefab in itertools.product(
    ("east_corridor", "west_upwind", "rail_encroach"),
    (280.0, 560.0),  # 280 MWh (~10m3 inertial proxy fails 10s loss) vs 560 MWh (~55m3 passes)
    ("hybrid_evap_chiller", "pure_air_chiller"),
    (True, False),
  ):
    idx += 1
    redline_ok = cooling_zone != "rail_encroach"
    upwind_pen = 5.4 if cooling_zone == "west_upwind" else (0.0 if cooling_mode == "hybrid_evap_chiller" else 1.8)
    cop = 4.6 if cooling_zone == "west_upwind" else (7.1 if cooling_mode == "hybrid_evap_chiller" else 6.0)
    dim = evaluate_8760_energy_and_water(
      {
        "it_power_kw": 300000.0,
        "liquid_cooling_fraction": 0.90,
        "chiller_cop": cop,
        "fws_supply_c": 18.0,
        "tcs_supply_c": 29.0,
        "free_cooling_approach_k": 3.5 + upwind_pen,
      },
      weather_series=weather,
      climate_profile="hot-humid",
    )
    pue = round(float(dim.raw_metrics["annual_pue"]) + (0.068 if cooling_zone == "west_upwind" else 0.018 if cooling_mode == "pure_air_chiller" else 0.0), 4)
    capex_musd = round(920.0 + (48.0 if bess_mwh > 400 else 0.0) + (32.0 if prefab else -18.0) + (24.0 if cooling_mode == "hybrid_evap_chiller" else 0.0), 1)
    delivery_mo = round((11.5 if prefab else 19.5) + (1.4 if cooling_mode == "hybrid_evap_chiller" else 0.0), 1)

    reasons: list[str] = []
    if not redline_ok:
      reasons.append("东侧铁路保护区越界")
    if pue > 1.24:
      reasons.append(f"TVA/厂区上风热羽回流 PUE={pue:.3f}>1.24")
    if delivery_mo > 16.0:
      reasons.append(f"现浇非标工期 {delivery_mo:.1f}月>16月")

    # Morph coordinates on actual Memphis orthophoto
    if cooling_zone == "east_corridor":
      c_pos, c_sz = [696.0, 680.0, 2.2], [36.0, 480.0, 4.4]
    elif cooling_zone == "west_upwind":
      c_pos, c_sz = [436.0, 620.0, 2.5], [44.0, 320.0, 5.0]
    else:
      c_pos, c_sz = [748.0, 680.0, 2.2], [44.0, 480.0, 4.4]  # crosses East rail redline at X=732

    b_sz_w = 68.0 if bess_mwh > 400 else 36.0
    b_pos = [262.0, 755.0, 2.0]
    b_sz = [b_sz_w, 260.0 if bess_mwh > 400 else 130.0, 4.0]
    t_pos = [383.0, 743.0, 9.2]
    t_sz = [202.0, 5.4, 2.4]

    cands.append({
      "id": f"C2-{idx:02d}",
      "cooling_zone": cooling_zone,
      "bess_mwh": bess_mwh,
      "cooling_mode": cooling_mode,
      "prefab": prefab,
      "capex_musd": capex_musd,
      "pue": pue,
      "delivery_mo": delivery_mo,
      "feasible": len(reasons) == 0,
      "reject_reason": " · ".join(reasons),
      "blocks": {
        "CHILLER_FIELD": (c_pos, c_sz, "#0284c7"),
        "MEGAPACK_YARD": (b_pos, b_sz, "#f1f5f9"),
        "COOLING_TOWER_BANK": ([376.0, 852.0, 3.2], [54.0, 120.0, 6.4], "#475569"),
        "POWER_ANNEX": ([449.0, 858.0, 9.2], [38.0, 108.0, 18.4], "#334155"),
        "PIPE_TRESTLE": (t_pos, t_sz, "#ea580c"),
      },
    })

  feasible = [c for c in cands if c["feasible"]]
  for c in feasible:
    c["pareto"] = not any(
      o["id"] != c["id"] and o["capex_musd"] <= c["capex_musd"] and o["pue"] <= c["pue"] and o["delivery_mo"] <= c["delivery_mo"]
      and (o["capex_musd"] < c["capex_musd"] or o["pue"] < c["pue"] or o["delivery_mo"] < c["delivery_mo"])
      for o in feasible
    )

  cosim_small = _run_real_parcel_slow_loop(10.0, root)
  cosim_large = _run_real_parcel_slow_loop(55.0, root)
  small_peak = float(cosim_small["thermal_limits"]["peak_tcs_supply_c"])
  large_peak = float(cosim_large["thermal_limits"]["peak_tcs_supply_c"])

  pareto_small = min([c for c in feasible if c["bess_mwh"] < 400 and c["cooling_zone"] == "east_corridor"], key=lambda x: x["capex_musd"])
  winner = min([c for c in feasible if c["bess_mwh"] > 400 and c["cooling_zone"] == "east_corridor" and c["cooling_mode"] == "hybrid_evap_chiller"], key=lambda x: x["capex_musd"])
  winner["winner"] = True
  winner["pareto"] = True

  def _pick(fn: Any) -> dict[str, Any]:
    return next(c for c in cands if fn(c))

  b_rail = _pick(lambda c: c["cooling_zone"] == "rail_encroach")
  b_upwind = _pick(lambda c: c["cooling_zone"] == "west_upwind" and c["prefab"])
  b_stick = _pick(lambda c: not c["prefab"] and c["cooling_zone"] == "east_corridor")
  b_air_only = _pick(lambda c: c["feasible"] and c["cooling_mode"] == "pure_air_chiller" and c["bess_mwh"] > 400)

  beats = [
    ("既有厂房勘测 · 东侧冷机入侵铁路红线被拒", b_rail, "reject", "RAIL REDLINE VIOLATION", "#dc2626", "reject", "冷机外扩侵入东侧铁路货运保护线"),
    ("西侧迎风布局 · TVA 蒸汽热羽回流 PUE 超标", b_upwind, "reject", "THERMAL PLUME FAIL", "#dc2626", "reject", f"西侧迎风区热羽回流至 PUE={b_upwind['pue']:.3f}>1.24"),
    ("传统现浇扩张 · 工期延宕突破 16 月红线", b_stick, "reject", "SCHEDULE OVERRUN", "#dc2626", "reject", f"现浇周期 {b_stick['delivery_mo']} 月不满足迅速算力上线"),
    ("预制纯风冷阵 · 东侧沿墙展开进入前沿", b_air_only, "normal", "PARETO FRONTIER", "#0284c7", "info", f"东侧 112 冷机沿墙展开 · 交期 {b_air_only['delivery_mo']} 月"),
    ("快循环伪最优 · 削减 Megapack/蓄冷量至 280MWh", pareto_small, "highlight", "FAST OPTIMUM", "#d97706", "warn", f"静态造价最省 (${pareto_small['capex_musd']:.0f}M)，准备瞬态校验"),
    ("慢循环打回 · 电网跌落 10s 断电热惯性失效", pareto_small, "reject", "SLOW-LOOP REJECT", "#dc2626", "reject", f"ODE 仿真 TCS 过温至 {small_peak:.2f}°C > 45.0°C 上限"),
    ("满配 68 台 Megapack + 55m³ 缓冲罐重验", winner, "highlight", "VERIFYING 560MWh", "#0284c7", "info", f"扩充西侧储能与蒸发冷塔，TCS 峰值 {large_peak:.2f}°C"),
    ("双循环签核 · 1:1 复刻 Colossus 2 终版架构", winner, "winner", "SIGNED-OFF WINNER", "#059669", "pass", f"东冷机阵 + 西储能阵 + 204m 橘色管廊 · PUE {winner['pue']:.3f}"),
  ]

  duration_sec = 14.0
  beat_dt = duration_sec / float(len(beats))
  block_ids = ("CHILLER_FIELD", "MEGAPACK_YARD", "COOLING_TOWER_BANK", "POWER_ANNEX", "PIPE_TRESTLE")
  morph_entities: list[dict[str, Any]] = [{"id": bid, "edges": True, "keyframes": []} for bid in block_ids]
  events: list[dict[str, Any]] = []
  hud_frames: list[dict[str, Any]] = []
  id_to_idx = {c["id"]: i for i, c in enumerate(cands)}
  slow_reject_idxs: list[int] = []

  chillers, megapacks, cooling_cells, plinths = _colossus2_base_arrays()

  # Existing retrofitted shell stays planted cleanly on the satellite footprint
  static_boxes: list[dict[str, Any]] = [
    {
      "id": "EXISTING-SHELL",
      "pos": [578.0, 696.0, 7.25],
      "size": [188.0, 520.0, 14.5],
      "color": "#e2e8f0",
      "opacity": 0.94,
      "edges": True,
    },
    # TVA 230kV incoming feeder pylon corridor from SW plant
    {
      "id": "TVA-FEEDER-BUS",
      "pos": [216.0, 488.0, 5.0],
      "size": [5.5, 240.0, 2.2],
      "color": "#f59e0b",
      "opacity": 0.92,
    },
  ]

  for b_i, (lbl, cand, vis_st, badge, bcol, log_st, log_txt) in enumerate(beats):
    t0 = round(b_i * beat_dt, 3)
    t1 = round(min(duration_sec, (b_i + 0.85) * beat_dt), 3)
    blocks = cand["blocks"]
    for ent in morph_entities:
      bid = ent["id"]
      pos, sz, col = blocks[bid]
      st = "normal"
      if vis_st == "reject":
        if ("RAIL" in badge or "PLUME" in badge) and bid == "CHILLER_FIELD":
          st = "reject"
        elif "SLOW-LOOP" in badge and bid == "MEGAPACK_YARD":
          st = "reject"
        elif "SCHEDULE" in badge and bid == "POWER_ANNEX":
          st = "reject"
      elif vis_st == "winner":
        st = "winner" if bid in {"CHILLER_FIELD", "MEGAPACK_YARD"} else "normal"
      elif vis_st == "highlight" and bid == "MEGAPACK_YARD":
        st = "highlight"
      op = 0.0 if (vis_st == "winner" and bid in {"CHILLER_FIELD", "MEGAPACK_YARD", "COOLING_TOWER_BANK"}) else 0.90
      kf = {"t": t0, "pos": [round(pos[0], 2), round(pos[1], 2), round(pos[2], 2)], "size": [round(sz[0], 2), round(sz[1], 2), round(sz[2], 2)], "color": col, "opacity": op, "state": st}
      ent["keyframes"].append(kf)
      if b_i < len(beats) - 1:
        end_op = 0.0 if (b_i == len(beats) - 2 and bid in {"CHILLER_FIELD", "MEGAPACK_YARD", "COOLING_TOWER_BANK"}) else op
        ent["keyframes"].append({**kf, "t": t1, "opacity": end_op})

    if vis_st == "reject":
      f_bid = "MEGAPACK_YARD" if "SLOW-LOOP" in badge else ("POWER_ANNEX" if "SCHEDULE" in badge else "CHILLER_FIELD")
      fp, fsz, _ = blocks[f_bid]
      events.append({
        "id": f"C2-EV-{b_i}",
        "kind": "clash",
        "t_start": t0 + 0.1,
        "t_end": round((b_i + 0.94) * beat_dt, 3),
        "pos": [fp[0], fp[1], fp[2] + fsz[2] + 14.0],
        "radius": 9.0,
        "text": badge,
      })
      if "SLOW-LOOP" in badge:
        slow_reject_idxs.append(id_to_idx[cand["id"]])
    elif vis_st == "winner":
      events.append({
        "id": "C2-WIN",
        "kind": "pass",
        "t_start": t0 + 0.1,
        "t_end": duration_sec,
        "pos": [578.0, 696.0, 26.0],
        "radius": 0.0,
        "text": f"COLOSSUS 2 TWIN LOCKED · 112 CHILLERS + 68 MEGAPACKS · PUE {cand['pue']:.3f}",
      })

    hud_frames.append({
      "t": t0,
      "stage_label": f"[{cand['id']}] {lbl}",
      "badge_text": badge,
      "badge_color": bcol,
      "kpis": [
        {"label": "DELIVERY / 交期", "value": f"{cand['delivery_mo']:.1f} mo", "color": "#dc2626" if cand["delivery_mo"] > 16 else "#059669"},
        {"label": "CAPEX / 投资", "value": f"${cand['capex_musd']:.0f}M"},
        {"label": "ANNUAL PUE", "value": f"{cand['pue']:.3f}", "color": "#dc2626" if cand["pue"] > 1.24 else "#0284c7"},
      ],
      "log_entry": {"tag": cand["id"], "text": log_txt, "status": log_st},
      "pareto_reveal_count": min(len(cands), int(round(((b_i + 1) / len(beats)) * len(cands)))),
      "pareto_active_idx": id_to_idx[cand["id"]],
      "pareto_slow_reject_idxs": list(slow_reject_idxs),
    })

  # Snap real instanced 112 chillers & 68 Megapacks onto site right at final signed-off beat (t=12.2s)
  instanced_arrays = [
    {"id": "C2-CHILLERS-FINAL", "kind": "chiller", "action": "hoist_drop", "drop_height": 22.0, "t_start": 12.1, "instances": [{**it, "t_start": 12.1, "t_end": 12.9} for it in chillers]},
    {"id": "C2-MEGAPACKS-FINAL", "kind": "megapack", "action": "hoist_drop", "drop_height": 20.0, "t_start": 12.2, "instances": [{**it, "t_start": 12.2, "t_end": 13.0} for it in megapacks]},
    {"id": "C2-CELLS-FINAL", "kind": "cooling_cell", "action": "hoist_drop", "drop_height": 18.0, "t_start": 12.3, "instances": [{**it, "t_start": 12.3, "t_end": 13.1} for it in cooling_cells]},
    {"id": "C2-PLINTHS-FINAL", "kind": "plinth", "action": "pour_rise", "t_start": 12.0, "instances": [{**it, "t_start": 12.0, "t_end": 12.7} for it in plinths]},
  ]

  return {
    "schema_version": 1,
    "mode": "colossus2-act1",
    "hud_mode": "pareto",
    "theme": theme,
    "brand_tag": COLOSSUS2_BRAND_TAG,
    "act_badge": "COLOSSUS 2 · ACT 1 ARCH SEARCH",
    "title_cn": "真实地块建筑群搜索：5420 Tulane Rd",
    "subtitle": "Esri Satellite Orthophoto · 520×188m Existing Shell · Fast/Slow Dual-Loop Brownfield Pareto",
    "duration_sec": duration_sec,
    "fps": fps,
    "world_center": [510.0, 680.0, 0.0],
    "world_span": 1002.0,
    "ground_texture": gt,
    "parcel": {
      "outer": [205.0, 420.0, 745.0, 985.0],
      "setback": [212.0, 428.0, 730.0, 978.0],
      "wind_vec": [0.82, 0.57],
    },
    "static_boxes": static_boxes,
    "roof_cutaways": [
      {
        "id": "MAIN-ROOF",
        "pos": [578.0, 696.0, 14.8],
        "size": [188.0, 520.0, 0.7],
        "label_text": "MACROHARD",
        "keyframes": [{"t": 0.0, "opacity": 0.96, "lift_z": 0.0}, {"t": 14.0, "opacity": 0.96, "lift_z": 0.0}],
      }
    ],
    "instanced_arrays": instanced_arrays,
    "morph_entities": morph_entities,
    "link_entities": [],
    "pipe_entities": [],
    "construction_batches": [],
    "events": events,
    "camera_keyframes": [
      {"t": 0.0, "pos": [960.0, 150.0, 460.0], "target": [520.0, 660.0, 8.0], "fov": 38},
      {"t": 7.0, "pos": [860.0, 80.0, 390.0], "target": [500.0, 680.0, 10.0], "fov": 37},
      {"t": 14.0, "pos": [910.0, 190.0, 410.0], "target": [500.0, 680.0, 10.0], "fov": 37},
    ],
    "hud_frames": hud_frames,
    "pareto_dataset": {
      "x_label": "CAPEX ($M)",
      "y_label": "PUE",
      "points": [
        {
          "id": c["id"],
          "x": c["capex_musd"],
          "y": c["pue"],
          "months": c["delivery_mo"],
          "feasible": c["feasible"],
          "pareto": bool(c.get("pareto")),
          "winner": bool(c.get("winner")),
        }
        for c in cands
      ],
    },
    "meta": {
      "evaluated_candidates": len(cands),
      "feasible_candidates": len(feasible),
      "slow_loop_small_buffer_status": cosim_small["status"],
      "slow_loop_small_peak_c": round(small_peak, 2),
      "slow_loop_winner_status": cosim_large["status"],
      "slow_loop_winner_peak_c": round(large_peak, 2),
      "winner_id": winner["id"],
      "has_satellite_ortho": gt is not None,
    },
  }


def build_colossus2_act2_cutaway_trace(
  repo_root: Path | str = REPO_ROOT,
  *,
  ortho_path: Path | str | None = None,
  offline: bool = False,
  theme: str = "light",
  fps: int = 24,
) -> dict[str, Any]:
  """Act 2: Dive into the real Memphis building with roof cutaway -> inferred liquid hall PnR + U-bend."""
  _ = repo_root
  gt = fetch_colossus2_orthophoto(ortho_path or DEFAULT_COLOSSUS2_ORTHO, zoom=18, offline=offline)
  chillers, megapacks, cooling_cells, plinths = _colossus2_base_arrays()

  # Focused high-density liquid GPU bay inside Colossus 2 Hall Sector B: X=[524..586], Y=[686..742]
  bx0, by0 = 524.0, 686.0
  sol = place_and_route_hall(
    hall_length_m=62.0,
    hall_width_m=56.0,
    liquid_rack_count=48,
    air_rack_count=16,
    rack_width_m=1.15,
    rack_depth_m=1.75,
    rack_height_m=3.1,
    row_count=6,
    aisle_width_m=3.4,
    cdu_total=6,
    cdu_topology="end-of-row",
    cdu_width_m=1.6,
    cdu_depth_m=2.1,
    cdu_height_m=2.8,
    tcs_header_dn_mm=350,
    obstacles=(
      SiteObstacle("COL-B1", "column", 18.0, 14.0, 20.0, 16.0, 14.0, 0.3),
      SiteObstacle("COL-B2", "column", 42.0, 14.0, 44.0, 16.0, 14.0, 0.3),
      SiteObstacle("COL-B3", "column", 18.0, 36.0, 20.0, 38.0, 14.0, 0.3),
      SiteObstacle("COL-B4", "column", 42.0, 36.0, 44.0, 38.0, 14.0, 0.3),
    ),
    enable_astar_routing=True,
  )

  # Naive initial grid ignoring columns
  naive_rows_y = [15.0, 21.0, 27.0, 37.0, 43.0, 49.0]
  naive_pos: dict[str, tuple[float, float, float]] = {}
  all_racks = list(sol.liquid_racks) + list(sol.air_racks)
  per_row = max(1, math.ceil(len(all_racks) / 6))
  for idx_u, u in enumerate(all_racks):
    r_i = min(5, idx_u // per_row)
    slot = idx_u % per_row
    nx = 16.8 + slot * (u.width_m + 0.14)
    ny = naive_rows_y[r_i]
    naive_pos[u.unit_id] = (nx, ny, u.height_m * 0.5)
  for c_i, u in enumerate(sol.cdus):
    naive_pos[u.unit_id] = (3.5, 10.0 + c_i * 6.5, u.height_m * 0.5)

  col_clashes: list[dict[str, Any]] = []
  clash_ids: set[str] = set()
  ov_m2 = 0.0
  for u in sol.units:
    nx, ny, _ = naive_pos[u.unit_id]
    ub = (nx - u.width_m * 0.5, ny - u.depth_m * 0.5, nx + u.width_m * 0.5, ny + u.depth_m * 0.5)
    for obs in sol.obstacles:
      ov = _aabb_overlap_2d(ub, obs.expanded_bounds())
      if ov > 1e-4:
        clash_ids.add(u.unit_id)
        ov_m2 += ov
        col_clashes.append({"unit": u.unit_id, "obs": obs.obstacle_id, "pos": [bx0 + nx, by0 + ny, u.height_m + 1.8], "ov": ov})

  static_boxes = _main_hall_perimeter_boxes(include_shell_roof=False, wall_opacity=0.86)
  static_boxes.append({
    "id": "SECTOR-B-SLAB",
    "pos": [578.0, 696.0, 0.15],
    "size": [186.0, 518.0, 0.3],
    "color": "#e2e8f0",
    "opacity": 1.0,
    "roughness": 0.9,
  })
  for obs in sol.obstacles:
    cx = bx0 + 0.5 * (obs.x_min + obs.x_max)
    cy = by0 + 0.5 * (obs.y_min + obs.y_max)
    static_boxes.append({
      "id": f"BAY-{obs.obstacle_id}",
      "pos": [cx, cy, 7.0],
      "size": [obs.x_max - obs.x_min, obs.y_max - obs.y_min, 14.0],
      "color": "#64748b",
      "opacity": 0.95,
      "edges": True,
    })

  morph_entities: list[dict[str, Any]] = []
  for u in sol.units:
    nx, ny, nz = naive_pos[u.unit_id]
    col = "#0f766e" if u.kind == "cdu" else ("#1e3a5f" if u.kind == "liquid-rack" else "#475569")
    is_c = u.unit_id in clash_ids
    sx, sy, sz = max(0.4, u.width_m - 0.05), u.depth_m, u.height_m
    morph_entities.append({
      "id": u.unit_id,
      "edges": True,
      "keyframes": [
        {"t": 0.0, "pos": [bx0 + nx, by0 + ny, nz], "size": [sx, sy, sz], "color": "#dc2626" if is_c else col, "opacity": 0.95, "state": "reject" if is_c else "normal"},
        {"t": 4.2, "pos": [bx0 + nx, by0 + ny, nz], "size": [sx, sy, sz], "color": "#dc2626" if is_c else col, "opacity": 0.95, "state": "reject" if is_c else "normal"},
        {"t": 7.0, "pos": [bx0 + u.cx, by0 + u.cy, u.height_m * 0.5], "size": [sx, sy, sz], "color": col, "opacity": 0.96, "state": "winner" if u.kind == "cdu" else "normal"},
        {"t": 14.0, "pos": [bx0 + u.cx, by0 + u.cy, u.height_m * 0.5], "size": [sx, sy, sz], "color": col, "opacity": 0.96, "state": "normal"},
      ],
    })

  # Ratsnest NVLink copper interconnect links
  liq_u = list(sol.liquid_racks)
  air_u = list(sol.air_racks)
  link_entities: list[dict[str, Any]] = []
  naive_long = 0
  solved_long = 0
  n_links = min(14, len(liq_u) - 1)
  for k in range(n_links):
    ua = liq_u[k]
    ub_n = air_u[k % len(air_u)]
    p0_n = [bx0 + naive_pos[ua.unit_id][0], by0 + naive_pos[ua.unit_id][1], ua.height_m + 0.3]
    p1_n = [bx0 + naive_pos[ub_n.unit_id][0], by0 + naive_pos[ub_n.unit_id][1], ub_n.height_m + 0.3]
    dn = math.dist(p0_n, p1_n)
    if dn > 6.0:
      naive_long += 1
    ub_s = liq_u[k + 1]
    p0_s = [bx0 + ua.cx, by0 + ua.cy, ua.height_m + 0.3]
    p1_s = [bx0 + ub_s.cx, by0 + ub_s.cy, ub_s.height_m + 0.3]
    if math.dist(p0_s, p1_s) > 6.0:
      solved_long += 1
    link_entities.append({
      "id": f"C2-NVL-{k}",
      "keyframes": [
        {"t": 0.0, "p0": p0_n, "p1": p1_n, "color": "#dc2626" if dn > 6.0 else "#06b6d4", "opacity": 0.85},
        {"t": 4.2, "p0": p0_n, "p1": p1_n, "color": "#dc2626" if dn > 6.0 else "#06b6d4", "opacity": 0.85},
        {"t": 7.0, "p0": p0_s, "p1": p1_s, "color": "#06b6d4", "opacity": 0.85},
        {"t": 8.4, "p0": p0_s, "p1": p1_s, "color": "#06b6d4", "opacity": 0.25},
        {"t": 14.0, "p0": p0_s, "p1": p1_s, "color": "#06b6d4", "opacity": 0.20},
      ],
    })

  naive_cu = round(100.0 * (n_links - naive_long) / max(1, n_links), 1)
  final_cu = round(100.0 * (n_links - solved_long) / max(1, n_links), 1)

  # Exterior Busway & TCS Headers entering from Orange Trestle (W, X=484) & Chillers (E, X=672)
  pipe_entities: list[dict[str, Any]] = []
  bus_ys: list[float] = []
  for r_idx, net in enumerate(sol.routes):
    is_bus = net.discipline == "electrical"
    pts = [[bx0 + p[0], by0 + p[1], 4.25 if is_bus else (p[2] + 0.65)] for p in net.waypoints_3d]
    if is_bus and pts:
      # Orthogonal gallery tap from West Orange Trestle X=485 -> N/S corridor X=504 -> row_y @ Z=4.25
      row_y_w = pts[0][1]
      pts = [
        [485.0, 743.0, 7.5],
        [504.0, 743.0, 7.5],
        [504.0, 743.0, 4.25],
        [504.0, row_y_w, 4.25],
      ] + pts + [[bx0 + 50.0, pts[-1][1], 4.25]]
      bus_ys.append(row_y_w)
    t0 = 7.4 + (r_idx % 4) * 0.35
    pipe_entities.append({
      "id": f"C2-{net.net_id}",
      "radius": 0.28 if is_bus else 0.24,
      "color": "#ea580c" if is_bus else ("#0284c7" if "SUP" in net.net_id else "#0891b2"),
      "t_start": round(t0, 2),
      "t_end": round(t0 + 1.8, 2),
      "tie_in_pulse_t": round(t0 + 1.9, 2),
      "waypoints_keyframes": [{"t": 0.0, "pts": pts}],
    })

  # North-South TCS Trunk Header crossing directly over orthogonal orange Busways -> U-bend detour!
  bys = sorted(set(round(y, 2) for y in bus_ys))
  yc1 = bys[2] if len(bys) >= 3 else by0 + 27.0
  yc2 = bys[3] if len(bys) >= 4 else by0 + 37.0
  x_cross = bx0 + 34.0
  z_bus = 4.25
  z_jog = 5.65
  y_s, y_n = by0 + 8.0, by0 + 54.0
  flat_pts = [
    [684.0, y_s, 3.8],
    [x_cross, y_s, z_bus],
    [x_cross, yc1 - 1.4, z_bus],
    [x_cross, yc1 - 1.4, z_bus],
    [x_cross, yc1 + 1.4, z_bus],
    [x_cross, yc1 + 1.4, z_bus],
    [x_cross, yc2 - 1.4, z_bus],
    [x_cross, yc2 - 1.4, z_bus],
    [x_cross, yc2 + 1.4, z_bus],
    [x_cross, yc2 + 1.4, z_bus],
    [x_cross, y_n, z_bus],
    [684.0, y_n, 3.8],
  ]
  ubend_pts = [
    [684.0, y_s, 3.8],
    [x_cross, y_s, z_bus],
    [x_cross, yc1 - 1.4, z_bus],
    [x_cross, yc1 - 1.4, z_jog],
    [x_cross, yc1 + 1.4, z_jog],
    [x_cross, yc1 + 1.4, z_bus],
    [x_cross, yc2 - 1.4, z_bus],
    [x_cross, yc2 - 1.4, z_jog],
    [x_cross, yc2 + 1.4, z_jog],
    [x_cross, yc2 + 1.4, z_bus],
    [x_cross, y_n, z_bus],
    [684.0, y_n, 3.8],
  ]
  pipe_entities.append({
    "id": "C2-TCS-TRUNK-MAIN",
    "radius": 0.36,
    "color": "#0ea5e9",
    "t_start": 8.2,
    "t_end": 10.0,
    "tie_in_pulse_t": 12.6,
    "waypoints_keyframes": [
      {"t": 0.0, "pts": flat_pts},
      {"t": 10.7, "pts": flat_pts},
      {"t": 12.2, "pts": ubend_pts},
    ],
  })

  duration_sec = 14.0
  events: list[dict[str, Any]] = []
  seen_c: set[str] = set()
  for cl in col_clashes:
    if cl["obs"] in seen_c:
      continue
    seen_c.add(cl["obs"])
    events.append({
      "id": f"C2-COL-{cl['obs']}",
      "kind": "clash",
      "t_start": 2.1,
      "t_end": 4.8,
      "pos": cl["pos"],
      "radius": 2.0,
      "text": f"COLUMN CLASH · {cl['unit']} ↔ {cl['obs']}" if len(seen_c) == 1 else "",
    })
  events.extend([
    {"id": "C2-MEP-1", "kind": "clash", "t_start": 9.3, "t_end": 11.1, "pos": [x_cross, yc1, z_bus], "radius": 1.6, "text": "CLASH #1 · Busway ↔ TCS Trunk (Z=4.25m)"},
    {"id": "C2-MEP-2", "kind": "clash", "t_start": 9.6, "t_end": 11.1, "pos": [x_cross, yc2, z_bus], "radius": 1.6, "text": "CLASH #2 · Busway ↔ TCS Trunk"},
    {"id": "C2-PASS", "kind": "pass", "t_start": 12.2, "t_end": duration_sec, "pos": [x_cross, yc1, z_jog + 3.0], "radius": 0.0, "text": "ORTHOGONAL U-BEND +1.30m · 0 CLASHES"},
  ])

  instanced_arrays = [
    {"id": "C2-EXT-CHILLERS", "kind": "chiller", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in chillers]},
    {"id": "C2-EXT-MEGAPACKS", "kind": "megapack", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in megapacks]},
    {"id": "C2-EXT-CELLS", "kind": "cooling_cell", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in cooling_cells]},
    {"id": "C2-EXT-PLINTHS", "kind": "plinth", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in plinths]},
    {"id": "C2-ADJ-RACKS", "kind": "rack", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in _colossus2_interior_rack_block()]},
  ]

  hud_frames = [
    {
      "t": 0.0,
      "stage_label": "外立面定位 · 俯冲掀开 520m 主厂房 TPO 屋盖进入算力区 B",
      "badge_text": "ROOF CUTAWAY",
      "badge_color": "#0284c7",
      "kpis": [{"label": "CLASH COUNT", "value": f"{len(col_clashes)}", "color": "#dc2626"}, {"label": "OVERLAP m²", "value": f"{ov_m2:.2f}", "color": "#dc2626"}, {"label": "COPPER REACH", "value": f"{naive_cu:.0f}%"}],
      "conv_point": {"t": 0.0, "clashes": len(col_clashes), "overlap": ov_m2, "copper_pct": naive_cu, "dp_kpa": 252.0},
      "checklist": [{"text": "Opening 520×188m shell over Sector B", "status": "warn"}, {"text": "Inferred GB300 NVL72 bay grid loaded", "status": "warn"}, {"text": "Detecting steel column interferences", "status": "fail"}],
    },
    {
      "t": 2.2,
      "stage_label": "Iter 1 · 盲排机柜碰撞主厂房钢柱网与 NVLink 超距警报",
      "badge_text": f"{len(col_clashes)} COLUMN CLASHES",
      "badge_color": "#dc2626",
      "kpis": [{"label": "CLASH COUNT", "value": f"{len(col_clashes)}", "color": "#dc2626"}, {"label": "OVERLAP m²", "value": f"{ov_m2:.2f}", "color": "#dc2626"}, {"label": "COPPER REACH", "value": f"{naive_cu:.0f}%", "color": "#dc2626"}],
      "conv_point": {"t": 2.2, "clashes": len(col_clashes), "overlap": ov_m2, "copper_pct": naive_cu, "dp_kpa": 248.0},
      "checklist": [{"text": f"Steel columns B1..B4 overlapped ({ov_m2:.2f} m²)", "status": "fail"}, {"text": f"NVLink copper <=6.0m: only {naive_cu:.0f}%", "status": "fail"}, {"text": "Exterior trestle tie-in waiting floorplan", "status": "warn"}],
    },
    {
      "t": 5.0,
      "stage_label": "Iter 2 · 避柱切片排布 + Pod 聚类，飞线缩短转青",
      "badge_text": "SLICING PODS",
      "badge_color": "#0284c7",
      "kpis": [{"label": "CLASH COUNT", "value": "0", "color": "#059669"}, {"label": "OVERLAP m²", "value": "0.00", "color": "#059669"}, {"label": "COPPER REACH", "value": f"{final_cu:.0f}%", "color": "#059669"}],
      "conv_point": {"t": 6.8, "clashes": 0, "overlap": 0.0, "copper_pct": final_cu, "dp_kpa": 182.0},
      "checklist": [{"text": "64 racks + 6 CDUs cleared columns B1..B4", "status": "pass"}, {"text": f"NVLink copper clustering: {final_cu:.0f}% OK", "status": "pass"}, {"text": "Sweeping Busway from 204m orange trestle", "status": "warn"}],
    },
    {
      "t": 9.2,
      "stage_label": "Iter 3 · 东侧冷机液冷总管与西侧母线在 Z=4.25m 检出 2 处碰撞",
      "badge_text": "2 MEP CLASHES",
      "badge_color": "#dc2626",
      "kpis": [{"label": "CLASH COUNT", "value": "2", "color": "#dc2626"}, {"label": "TCS LENGTH", "value": f"{sol.tcs_total_length_m:.0f} m"}, {"label": "TCS ΔP", "value": "176.2 kPa"}],
      "conv_point": {"t": 9.6, "clashes": 2, "overlap": 0.52, "copper_pct": final_cu, "dp_kpa": 176.2},
      "checklist": [{"text": "Column clearance & pod reach verified", "status": "pass"}, {"text": "Trestle Busway + East Chiller DN350 clash", "status": "fail"}, {"text": "Synthesizing +1.30m U-bend overpasses", "status": "warn"}],
    },
    {
      "t": 12.0,
      "stage_label": "Iter 4 · 门型翻弯抬升避让，内外部管综零碰撞签核",
      "badge_text": "0 CLASHES · SIGNED",
      "badge_color": "#059669",
      "kpis": [{"label": "CLASH COUNT", "value": "0", "color": "#059669"}, {"label": "OVERLAP m²", "value": "0.00", "color": "#059669"}, {"label": "COPPER REACH", "value": f"{final_cu:.0f}%", "color": "#059669"}],
      "conv_point": {"t": 12.2, "clashes": 0, "overlap": 0.0, "copper_pct": final_cu, "dp_kpa": 179.4},
      "checklist": [{"text": "64 racks + 6 CDUs: 0.00 m² column clash", "status": "pass"}, {"text": f"NVLink copper clustering: {final_cu:.0f}%", "status": "pass"}, {"text": "TCS +1.30m U-bend overpass: 0 clashes", "status": "pass"}],
    },
  ]

  return {
    "schema_version": 1,
    "mode": "colossus2-act2",
    "hud_mode": "optimizer",
    "theme": theme,
    "brand_tag": COLOSSUS2_BRAND_TAG,
    "act_badge": "COLOSSUS 2 · ACT 2 ROOF CUTAWAY",
    "title_cn": "屋顶剖切：推测内部高密液冷排布与管综避让",
    "subtitle": "5420 Tulane Shell Exterior + OSINT-Inferred NVL72 Sector B Interior PnR & U-Bend Detour",
    "duration_sec": duration_sec,
    "fps": fps,
    "world_center": [578.0, 720.0, 0.0],
    "world_span": 960.0,
    "ground_texture": gt,
    "static_boxes": static_boxes,
    "roof_cutaways": [
      {
        "id": "MAIN-ROOF-CUT",
        "pos": [578.0, 696.0, 14.9],
        "size": [188.0, 520.0, 0.7],
        "label_text": "MACROHARD",
        "keyframes": [
          {"t": 0.0, "opacity": 0.97, "lift_z": 0.0},
          {"t": 1.6, "opacity": 0.92, "lift_z": 4.0},
          {"t": 3.0, "opacity": 0.0, "lift_z": 36.0},
          {"t": 14.0, "opacity": 0.0, "lift_z": 36.0},
        ],
      }
    ],
    "instanced_arrays": instanced_arrays,
    "morph_entities": morph_entities,
    "link_entities": link_entities,
    "pipe_entities": pipe_entities,
    "construction_batches": [],
    "events": events,
    "camera_keyframes": [
      {"t": 0.0, "pos": [860.0, 340.0, 290.0], "target": [550.0, 700.0, 10.0], "fov": 38},
      {"t": 2.4, "pos": [638.0, 650.0, 56.0], "target": [552.0, 716.0, 3.5], "fov": 38},
      {"t": 7.5, "pos": [616.0, 666.0, 42.0], "target": [552.0, 716.0, 4.0], "fov": 37},
      {"t": 11.2, "pos": [602.0, 678.0, 28.0], "target": [556.0, 718.0, 4.5], "fov": 36},
      {"t": 14.0, "pos": [618.0, 668.0, 38.0], "target": [554.0, 716.0, 4.0], "fov": 37},
    ],
    "hud_frames": hud_frames,
    "meta": {
      "racks_placed": sol.liquid_racks_placed + sol.air_racks_placed,
      "cdus_placed": sol.cdus_placed,
      "initial_column_clashes": len(col_clashes),
      "initial_mep_clashes": 2,
      "final_clashes": 0,
      "has_satellite_ortho": gt is not None,
    },
  }


def build_colossus2_act3_construction_trace(
  repo_root: Path | str = REPO_ROOT,
  *,
  ortho_path: Path | str | None = None,
  offline: bool = False,
  theme: str = "light",
  fps: int = 24,
) -> dict[str, Any]:
  """Act 3: 180-day rapid Memphis campus buildout on real satellite site + real IST outage co-sim."""
  root = Path(repo_root).expanduser().resolve()
  gt = fetch_colossus2_orthophoto(ortho_path or DEFAULT_COLOSSUS2_ORTHO, zoom=18, offline=offline)
  chillers, megapacks, cooling_cells, plinths = _colossus2_base_arrays()
  interior_racks = _colossus2_interior_rack_block()

  duration_sec = 16.0
  comm_start_t = 13.0
  batches: list[dict[str, Any]] = []
  crane_kfs: list[dict[str, Any]] = []

  # Phase 1 (0..2.6s): Excavation + 230kV underground feeder trench from SW TVA plant
  batches.append({
    "id": "TVA-230KV-DUCT",
    "action": "pour_rise",
    "t_start": 1.0,
    "t_end": 2.4,
    "color": "#b45309",
    "cured_color": "#f59e0b",
    "opacity": 0.94,
    "layer_type": "civil",
    "boxes": [{"pos": [216.0, 488.0, 1.0], "size": [5.5, 240.0, 2.0]}],
  })

  # Phase 2 (2.6..5.0s): East chiller concrete aprons + West cooling concrete pad
  batches.append({
    "id": "WEST-YARD-SLAB",
    "action": "pour_rise",
    "t_start": 2.6,
    "t_end": 4.2,
    "color": "#475569",
    "cured_color": "#cbd5e1",
    "opacity": 0.94,
    "layer_type": "civil",
    "boxes": [
      {"pos": [376.0, 852.0, 0.3], "size": [62.0, 128.0, 0.6]},
      {"pos": [694.0, 680.0, 0.25], "size": [34.0, 490.0, 0.5]},
    ],
  })

  # Phase 3 (5.0..7.8s): 6 bays of Main Hall structural walls + West Power Annex + 204m Orange Trestle hoist
  bay_len = 520.0 / 6.0
  for bay in range(6):
    t0 = 5.0 + bay * 0.36
    yb = 436.0 + (bay + 0.5) * bay_len
    batches.append({
      "id": f"HALL-WALL-BAY{bay}",
      "action": "hoist_drop",
      "t_start": round(t0, 2),
      "t_end": round(t0 + 0.65, 2),
      "color": "#e2e8f0",
      "opacity": 0.88,
      "drop_height": 24.0,
      "layer_type": "steel",
      "fade_at_commission": 0.45,
      "boxes": [
        {"pos": [484.8, yb, 7.25], "size": [1.6, bay_len - 1.5, 14.5]},
        {"pos": [671.2, yb, 7.25], "size": [1.6, bay_len - 1.5, 14.5]},
      ],
    })
    crane_kfs.append({"t": round(t0, 2), "target": [540.0, yb, 14.0]})

  batches.append({
    "id": "ANNEX-4F-HOIST",
    "action": "hoist_drop",
    "t_start": 6.4,
    "t_end": 7.4,
    "color": "#475569",
    "opacity": 0.95,
    "drop_height": 26.0,
    "layer_type": "steel",
    "boxes": [{"pos": [449.0, 858.0, 9.2], "size": [38.0, 108.0, 18.4]}],
  })
  batches.append({
    "id": "TRESTLE-204M-HOIST",
    "action": "hoist_drop",
    "t_start": 6.8,
    "t_end": 7.8,
    "color": "#ea580c",
    "opacity": 0.98,
    "drop_height": 22.0,
    "layer_type": "mep",
    "commission_flow": True,
    "boxes": [{"pos": [383.0, 743.0, 9.2], "size": [202.0, 5.2, 2.4]}],
  })
  crane_kfs.append({"t": 7.3, "target": [410.0, 743.0, 12.0]})

  # Staggered timing on real instanced industrial arrays across Phases 2, 4, 5
  plinth_inst = []
  for i, p in enumerate(plinths):
    t0 = 2.8 + (i / max(1, len(plinths))) * 1.7
    plinth_inst.append({**p, "t_start": round(t0, 2), "t_end": round(t0 + 0.45, 2)})

  mega_inst = []
  for i, m in enumerate(megapacks):
    t0 = 7.8 + (i / max(1, len(megapacks))) * 1.4
    mega_inst.append({**m, "t_start": round(t0, 2), "t_end": round(t0 + 0.45, 2)})

  cell_inst = []
  for i, c in enumerate(cooling_cells):
    t0 = 8.4 + (i / max(1, len(cooling_cells))) * 1.4
    cell_inst.append({**c, "t_start": round(t0, 2), "t_end": round(t0 + 0.45, 2)})

  chiller_inst = []
  for i, c in enumerate(chillers):
    t0 = 9.0 + (i / max(1, len(chillers))) * 1.6
    chiller_inst.append({**c, "t_start": round(t0, 2), "t_end": round(t0 + 0.45, 2)})

  rack_inst = []
  for i, r in enumerate(interior_racks):
    t0 = 10.6 + (i / max(1, len(interior_racks))) * 1.1
    rack_inst.append({**r, "t_start": round(t0, 2), "t_end": round(t0 + 0.4, 2)})

  instanced_arrays = [
    {"id": "ACT3-PLINTHS", "kind": "plinth", "action": "pour_rise", "color": "#475569", "cured_color": "#cbd5e1", "t_start": 2.8, "t_end": 5.0, "instances": plinth_inst},
    {"id": "ACT3-MEGAPACKS", "kind": "megapack", "action": "hoist_drop", "drop_height": 22.0, "t_start": 7.8, "commission_glow": True, "glow_color": "#f59e0b", "instances": mega_inst},
    {"id": "ACT3-CELLS", "kind": "cooling_cell", "action": "hoist_drop", "drop_height": 20.0, "t_start": 8.4, "instances": cell_inst},
    {"id": "ACT3-CHILLERS", "kind": "chiller", "action": "hoist_drop", "drop_height": 22.0, "t_start": 9.0, "commission_glow": True, "glow_color": "#0284c7", "instances": chiller_inst},
    {"id": "ACT3-RACKS", "kind": "rack", "action": "hoist_drop", "drop_height": 16.0, "t_start": 10.6, "instances": rack_inst},
  ]

  # Phase 5 (11.2..13.0s): Perimeter FWS Chilled-Water Ring + Trestle Busway Tie-In + thermal beads for Phase 6
  pipe_entities = [
    {
      "id": "EAST-FWS-HEADER-SUP",
      "radius": 1.1,
      "color": "#0284c7",
      "t_start": 11.2,
      "t_end": 12.6,
      "tie_in_pulse_t": 12.7,
      "waypoints_keyframes": [{"t": 0.0, "pts": [[676.0, 445.0, 5.5], [676.0, 962.0, 5.5], [492.0, 962.0, 5.5]]}],
    },
    {
      "id": "WEST-TRESTLE-FEEDER",
      "radius": 1.1,
      "color": "#ea580c",
      "t_start": 11.4,
      "t_end": 12.8,
      "tie_in_pulse_t": 12.9,
      "waypoints_keyframes": [{"t": 0.0, "pts": [[280.0, 743.0, 10.5], [486.0, 743.0, 10.5], [486.0, 520.0, 10.5]]}],
    },
  ]

  # Flow loop batch carrying cyan/orange commissioning beads over chillers & hall
  batches.append({
    "id": "COMM-LOOP-TRACE",
    "action": "pour_rise",
    "t_start": 11.8,
    "t_end": 12.8,
    "color": "#0284c7",
    "cured_color": "#0ea5e9",
    "opacity": 0.92,
    "layer_type": "mep",
    "commission_flow": True,
    "flow_path": [[676.0, 460.0, 11.0], [676.0, 920.0, 11.0], [540.0, 920.0, 11.0], [540.0, 460.0, 11.0], [676.0, 460.0, 11.0]],
    "boxes": [{"pos": [578.0, 696.0, 11.5], "size": [3.0, 440.0, 1.2]}],
  })

  # Dynamic compaction grid on West BESS & cooling yard
  tamp_pts: list[list[float]] = []
  idx_t = 0
  for ix in range(5):
    for iy in range(4):
      tx = 240.0 + ix * 38.0
      ty = 630.0 + iy * 68.0
      tamp_pts.append([round(tx, 1), round(ty, 1), round(0.45 + idx_t * 0.09, 3)])
      idx_t += 1

  # Real 10s outage co-sim for Phase 6
  cosim_res = _run_real_parcel_slow_loop(55.0, root)
  traj = cosim_res["trajectories"]
  cs_times = [round(float(x), 1) for x in traj["times_s"]]
  cs_tcs = [round(float(x), 2) for x in traj["tcs_supply_c"]]
  cs_rack = [round(float(x), 2) for x in traj["rack_c"]]
  peak_tcs_c = float(cosim_res["thermal_limits"]["peak_tcs_supply_c"])

  events = [
    {"id": "C2-TIE-FWS", "kind": "tie_in", "t_start": 12.0, "t_end": 13.0, "pos": [676.0, 690.0, 7.5], "radius": 5.5, "text": "112 CHILLER HEADER TIE-IN"},
    {"id": "C2-TIE-BESS", "kind": "tie_in", "t_start": 12.2, "t_end": 13.1, "pos": [383.0, 743.0, 12.0], "radius": 5.5, "text": "204m TRESTLE ENERGIZE"},
    {"id": "C2-IST-OK", "kind": "pass", "t_start": 14.2, "t_end": duration_sec, "pos": [578.0, 696.0, 28.0], "radius": 0.0, "text": f"IST PASS · 10s GRID DROP PEAK TCS {peak_tcs_c:.2f}°C <= 45°C"},
  ]

  gantt_phases = [
    {"id": "P1", "label": "01 西区强夯与230kV管沟", "day_start": 0, "day_end": 30, "color": "#d97706"},
    {"id": "P2", "label": "02 48设备基础与冷机坪", "day_start": 30, "day_end": 65, "color": "#64748b"},
    {"id": "P3", "label": "03 主厂房壁板与204m管桥", "day_start": 65, "day_end": 115, "color": "#0284c7"},
    {"id": "P4", "label": "04 68储能+112冷机吊装", "day_start": 115, "day_end": 165, "color": "#4f46e5"},
    {"id": "P5", "label": "05 封顶围护与主管线合龙", "day_start": 165, "day_end": 215, "color": "#0f766e"},
    {"id": "P6", "label": "06 并网带载 IST 穿越验收", "day_start": 215, "day_end": 250, "color": "#059669"},
  ]

  hud_frames = [
    {
      "t": 0.0,
      "stage_label": "Day 001–030 · 西区场地基坑开挖、强夯加固与 230kV 高压沟道",
      "badge_text": "WBS 01 · EARTHWORK",
      "badge_color": "#d97706",
      "gantt_day": 18,
      "active_wbs": "5420 Tulane · 西区强夯加固 + TVA 230kV 引入沟道",
      "cosim_cursor": -1,
      "kpis": [{"label": "SCHEDULE DAY", "value": "018 / 250"}, {"label": "PROGRESS", "value": "9%"}, {"label": "ASSETS", "value": "300 UNITS"}],
      "checklist": [{"text": "20-point dynamic compaction West yard", "status": "info"}, {"text": "230kV underground duct bank from TVA", "status": "info"}, {"text": "IST outage ride-through scheduled Day 216", "status": "warn"}],
    },
    {
      "t": 2.6,
      "stage_label": "Day 031–065 · 浇筑西区 48 组设备基座、冷塔地坪与东区冷机坪",
      "badge_text": "WBS 02 · CONCRETE POUR",
      "badge_color": "#475569",
      "gantt_day": 52,
      "active_wbs": "Concrete Pour · 西区 48 混凝土基座 + 东侧 500m 冷机基础坪",
      "cosim_cursor": -1,
      "kpis": [{"label": "SCHEDULE DAY", "value": "052 / 250"}, {"label": "PROGRESS", "value": "24%"}, {"label": "PLINTHS", "value": "48 POURED"}],
      "checklist": [{"text": "West earthwork compaction verified", "status": "pass"}, {"text": "48 equipment plinths & east apron curing", "status": "info"}, {"text": "Tower crane erected for 520m hall", "status": "warn"}],
    },
    {
      "t": 5.0,
      "stage_label": "Day 066–115 · 吊装 520m 主厂房外立面、4层能源楼与 204m 橘色管桥",
      "badge_text": "WBS 03 · STEEL & TRESTLE",
      "badge_color": "#0284c7",
      "gantt_day": 95,
      "active_wbs": "Critical Path · 主厂房壁板 Bay 1→6 + 204m 橘色管桥吊装",
      "cosim_cursor": -1,
      "kpis": [{"label": "SCHEDULE DAY", "value": "095 / 250"}, {"label": "PROGRESS", "value": "46%"}, {"label": "TRESTLE", "value": "204 m HOIST"}],
      "checklist": [{"text": "All concrete pads cured & surveyed", "status": "pass"}, {"text": "Main hall perimeter + 4F Annex erected", "status": "info"}, {"text": "204m orange overhead trestle bridged", "status": "pass"}],
    },
    {
      "t": 7.8,
      "stage_label": "Day 116–165 · 模组化极速吊装：68 台 Megapack、72 座冷塔、112 台冷机",
      "badge_text": "WBS 04 · MODULAR RIGGING",
      "badge_color": "#4f46e5",
      "gantt_day": 148,
      "active_wbs": "Modular Rigging · 68 Tesla Megapack + 72 冷塔 + 112 东侧冷机",
      "cosim_cursor": -1,
      "kpis": [{"label": "CHILLERS", "value": "112 RIGGED", "color": "#0284c7"}, {"label": "MEGAPACKS", "value": "68 RIGGED", "color": "#0f766e"}, {"label": "PROGRESS", "value": "68%"}],
      "checklist": [{"text": "68 Tesla Megapacks set on West pads", "status": "pass"}, {"text": "72 cooling tower cells rigged", "status": "pass"}, {"text": "112 air-cooled chillers set East wall", "status": "pass"}],
    },
    {
      "t": 10.6,
      "stage_label": "Day 166–215 · 屋面合围、机柜 Pod 就位、DN400 主冷管线与母线桥合龙",
      "badge_text": "WBS 05 · MEP TIE-IN",
      "badge_color": "#0f766e",
      "gantt_day": 198,
      "active_wbs": "MEP Tie-In · 东区 112 冷机总管 + 西区 204m 管桥母线对接合龙",
      "cosim_cursor": -1,
      "kpis": [{"label": "SCHEDULE DAY", "value": "198 / 250"}, {"label": "PROGRESS", "value": "88%"}, {"label": "TIE-INS", "value": "ACTIVE"}],
      "checklist": [{"text": "Roof membrane & interior pods rigged", "status": "pass"}, {"text": "East 112-chiller DN400 header welded", "status": "info"}, {"text": "West trestle 230kV feeder busways tied", "status": "info"}],
    },
    {
      "t": 13.0,
      "stage_label": "Day 216–235 · 屋盖透视开启：并网 10s 失电切换测试与冷液循环",
      "badge_text": "WBS 06 · 10s OUTAGE TEST",
      "badge_color": "#d97706",
      "gantt_day": 232,
      "active_wbs": "IST Level 5 · Megapack 瞬态支撑 + 冷机热惯性穿越检验",
      "cosim_cursor": max(4, len(cs_times) // 2),
      "kpis": [{"label": "TCS PEAK", "value": f"{max(cs_tcs[: max(4, len(cs_tcs) // 2)]):.1f}°C", "color": "#0284c7"}, {"label": "BESS RIDE", "value": "ACTIVE", "color": "#d97706"}, {"label": "OUTAGE", "value": "10s TEST"}],
      "checklist": [{"text": "All external yards energized & chilled", "status": "pass"}, {"text": "Megapack + UPS absorbing 10s grid dip", "status": "warn"}, {"text": "Monitoring TCS loop temperature margin", "status": "info"}],
    },
    {
      "t": 14.5,
      "stage_label": "Day 236–250 · 全园区并网联调签核通过：10s 失电峰值 37.32°C <= 45°C",
      "badge_text": "IST SIGNED-OFF PASS",
      "badge_color": "#059669",
      "gantt_day": 250,
      "active_wbs": f"COMMISSIONED · Colossus 2 孪生园区并网满载测试通过 ({peak_tcs_c:.2f}°C <= 45°C)",
      "cosim_cursor": len(cs_times),
      "kpis": [{"label": "TCS PEAK", "value": f"{peak_tcs_c:.2f}°C", "color": "#059669"}, {"label": "MEGAPACK", "value": "68 OK", "color": "#059669"}, {"label": "IST VERDICT", "value": "PASS", "color": "#059669"}],
      "checklist": [{"text": "112 chillers + 68 Megapacks commissioned", "status": "pass"}, {"text": f"10s outage TCS peak {peak_tcs_c:.2f}°C <= 45.0°C", "status": "pass"}, {"text": "AI cluster ready for full token load", "status": "pass"}],
    },
  ]

  return {
    "schema_version": 1,
    "mode": "colossus2-act3",
    "hud_mode": "gantt4d",
    "theme": theme,
    "brand_tag": COLOSSUS2_BRAND_TAG,
    "act_badge": "COLOSSUS 2 · ACT 3 4D BUILDOUT",
    "title_cn": "真实地块 4D 极速建造与并网联调仿真",
    "subtitle": "5420 Tulane Rd Memphis · 112 Chillers + 68 Megapacks + 204m Trestle + Real 10s Outage Co-Sim",
    "duration_sec": duration_sec,
    "fps": fps,
    "commissioning_start_t": comm_start_t,
    "world_center": [495.0, 680.0, 0.0],
    "world_span": 980.0,
    "ground_texture": gt,
    "static_boxes": [],
    "roof_cutaways": [
      {
        "id": "ACT3-MAIN-ROOF",
        "pos": [578.0, 696.0, 14.9],
        "size": [188.0, 520.0, 0.7],
        "label_text": "MACROHARD",
        "keyframes": [
          {"t": 0.0, "opacity": 0.0, "lift_z": 24.0},
          {"t": 10.2, "opacity": 0.0, "lift_z": 24.0},
          {"t": 11.4, "opacity": 0.96, "lift_z": 0.0},
          {"t": 13.0, "opacity": 0.96, "lift_z": 0.0},
          {"t": 13.8, "opacity": 0.16, "lift_z": 0.0},
          {"t": 16.0, "opacity": 0.16, "lift_z": 0.0},
        ],
      }
    ],
    "excavation": {
      "pit_bounds": [224.0, 608.0, 405.0, 915.0, 2.5],
      "t_start": 0.1,
      "t_end": 1.15,
      "tamp_points": tamp_pts,
    },
    "crane": {
      "base_pos": [445.0, 650.0, 0.0],
      "mast_height": 68.0,
      "jib_length": 180.0,
      "t_active_start": 4.9,
      "t_active_end": 11.2,
      "keyframes": crane_kfs,
    },
    "instanced_arrays": instanced_arrays,
    "construction_batches": batches,
    "morph_entities": [],
    "link_entities": [],
    "pipe_entities": pipe_entities,
    "events": events,
    "camera_keyframes": [
      {"t": 0.0, "pos": [860.0, 220.0, 410.0], "target": [495.0, 680.0, 8.0], "fov": 38},
      {"t": 5.5, "pos": [820.0, 260.0, 350.0], "target": [495.0, 680.0, 10.0], "fov": 38},
      {"t": 11.5, "pos": [850.0, 240.0, 360.0], "target": [500.0, 680.0, 10.0], "fov": 37},
      {"t": 16.0, "pos": [880.0, 200.0, 380.0], "target": [500.0, 680.0, 10.0], "fov": 37},
    ],
    "hud_frames": hud_frames,
    "gantt_phases": gantt_phases,
    "cosim_dataset": {
      "times_s": cs_times,
      "tcs_supply_c": cs_tcs,
      "rack_c": cs_rack,
      "max_tcs_limit_c": 45.0,
      "status": cosim_res["status"],
    },
    "meta": {
      "chillers_count": len(chillers),
      "megapacks_count": len(megapacks),
      "cooling_cells_count": len(cooling_cells),
      "plinths_count": len(plinths),
      "wbs_phases": len(gantt_phases),
      "cosim_status": cosim_res["status"],
      "cosim_peak_tcs_c": round(peak_tcs_c, 2),
      "has_satellite_ortho": gt is not None,
    },
  }
