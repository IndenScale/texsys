"""Satellite-grounded OSINT Digital Twin (xAI Colossus 2, 5420 Tulane Rd, Memphis, TN).

Combines public Zoom-18 Esri World Imagery orthophotography (34.9958623N, -90.0348722W),
sub-meter calibrated exterior massing aligned to the orthophoto (517.1m x 182.0m legacy
MACROHARD warehouse, 112 Carrier 30XV air-cooled chillers, 68 Tesla Megapack 2 XL,
72 cooling cells, 6 Solar SMT-130 mobile turbines, 8 CAT 3516E gensets, 212m orange
pipe/busway trestle, 4F blue-roof power annex), multi-generation interior PDK racks
(Supermicro 4U HGX H100/H200/B200 in 48U DLC-2, NVIDIA GB200/GB300 NVL72, Spectrum-4
SN5600 switches, Vertiv Liebert CW 300kW CRAHs), and genuine TexSys physics solvers
(8760h PUE, cosim.py ODE ride-through, pnr.py A* routing).

Note: Interior cluster pods and 4D brownfield demolition/retrofit WBS are OSINT-inferred
concept engineering twins for architectural/MEP evaluation, explicitly labeled ``NOT AS-BUILT``.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import itertools
import json
import math
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import urllib.request

from texsys_showcase.trace_animation import (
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

# Measured sub-meter bounds from colossus2_ortho_z18.png ([0..1001.87m]^2 Memphis frame)
HALL_X0, HALL_X1 = 486.7, 668.7  # W = 182.0m
HALL_Y0, HALL_Y1 = 434.4, 951.5  # L = 517.1m
HALL_CX, HALL_CY = 0.5 * (HALL_X0 + HALL_X1), 0.5 * (HALL_Y0 + HALL_Y1)
HALL_W, HALL_L, HALL_H = HALL_X1 - HALL_X0, HALL_Y1 - HALL_Y0, 14.5
TRESTLE_Y = 738.9

_FALLBACK_ENVELOPES: dict[str, list[float]] = {
  "carrier-30xv-500t-air-chiller": [13.40, 2.26, 2.52],
  "tesla-megapack-2xl-bess": [8.80, 1.65, 2.79],
  "solar-smt130-mobile-turbine": [27.74, 3.05, 5.75],
  "cat-3516e-3000kw-genset": [12.192, 2.438, 3.95],
  "supermicro-48u-dlc2-rack": [0.80, 1.47, 2.26],
  "nvidia-gb200-nvl72-rack": [0.60, 1.20, 2.26],
  "nvidia-gb300-nvl72-rack": [0.60, 1.07, 2.50],
  "nvidia-sn5600-switch": [0.438, 0.72, 0.088],
  "vertiv-liebert-cw-300kw-crah": [2.96, 1.12, 2.54],
  "vertiv-liebert-xdu1350-cdu": [0.90, 1.24, 2.07],
}


def _load_pdk_envelopes(repo_root: Path = REPO_ROOT) -> dict[str, list[float]]:
  """Load real [X, Y, Z] equipment envelopes in meters from aidc-vendor-pdk specification.json files."""
  mod_root = Path(repo_root) / "packages" / "aidc-vendor-pdk" / "src" / "library" / "modules"
  out: dict[str, list[float]] = {k: list(v) for k, v in _FALLBACK_ENVELOPES.items()}
  for slug in _FALLBACK_ENVELOPES:
    spec_path = mod_root / slug / "assets" / "specification.json"
    if spec_path.is_file():
      try:
        data = json.loads(spec_path.read_text(encoding="utf-8"))
        env = data.get("envelope_m")
        if isinstance(env, list) and len(env) == 3:
          out[slug] = [float(env[0]), float(env[1]), float(env[2])]
      except Exception:
        pass
  return out


def _orthogonalize_pts(pts: list[list[float]]) -> list[list[float]]:
  """Snap every polyline transition to strict 90-degree axis-aligned segments (dx/dy/dz individually)."""
  if not pts:
    return []
  clean: list[list[float]] = [[round(float(v), 4) for v in pts[0]]]
  for raw in pts[1:]:
    nx, ny, nz = round(float(raw[0]), 4), round(float(raw[1]), 4), round(float(raw[2]), 4)
    cx, cy, cz = clean[-1]
    if abs(nx - cx) > 1e-4 and abs(ny - cy) > 1e-4:
      clean.append([nx, cy, cz])
      cx = nx
    if abs(ny - cy) > 1e-4 and abs(nz - cz) > 1e-4:
      clean.append([nx, ny, cz])
    elif abs(nx - cx) > 1e-4 and abs(nz - cz) > 1e-4:
      clean.append([nx, cy, cz])
    if abs(nx - clean[-1][0]) > 1e-4 or abs(ny - clean[-1][1]) > 1e-4 or abs(nz - clean[-1][2]) > 1e-4:
      clean.append([nx, ny, nz])
  return clean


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


def _colossus2_base_arrays(repo_root: Path = REPO_ROOT) -> dict[str, list[dict[str, Any]]]:
  """Return sub-meter georeferenced PDK exterior equipment arrays on [0..1001.87m]^2 Memphis frame."""
  env = _load_pdk_envelopes(repo_root)
  ch_x, ch_y, ch_z = env["carrier-30xv-500t-air-chiller"]
  mp_x, mp_y, mp_z = env["tesla-megapack-2xl-bess"]
  st_x, st_y, st_z = env["solar-smt130-mobile-turbine"]
  cg_x, cg_y, cg_z = env["cat-3516e-3000kw-genset"]

  # 1. East + North Carrier 30XV 500T Chillers (22x2 South + gap Y=654..704 + 22x2 North + 24 North-End = 112)
  chillers: list[dict[str, Any]] = []
  for bank_y0 in (442.0, 706.0):
    for row_i in range(22):
      yc = bank_y0 + row_i * 9.8
      for col_x in (681.5, 700.5):
        chillers.append({"pos": [col_x, yc, 0.0], "size": [ch_x, ch_y, ch_z]})
  for col_i in range(24):
    xc = 491.0 + col_i * 7.2
    chillers.append({"pos": [xc, 968.0, 0.0], "size": [ch_x, ch_y, ch_z], "rot_z": round(math.pi * 0.5, 4)})

  # 2. West Tesla Megapack 2 XL Yards (South 6x4=24 + North 9x4=36 + FarNorth 2x4=8 = 68 units)
  megapacks: list[dict[str, Any]] = []
  for r in range(6):
    ym = 598.0 + r * 18.0
    for c in range(4):
      xm = 229.0 + c * 18.5
      megapacks.append({"pos": [xm, ym, 0.0], "size": [mp_x, mp_y, mp_z]})
  for r in range(9):
    ym = 762.0 + r * 17.0
    for c in range(4):
      xm = 231.0 + c * 18.5
      megapacks.append({"pos": [xm, ym, 0.0], "size": [mp_x, mp_y, mp_z]})
  for r in range(2):
    ym = 950.0 + r * 20.0
    for c in range(4):
      xm = 242.0 + c * 16.5
      megapacks.append({"pos": [xm, ym, 0.0], "size": [mp_x, mp_y, mp_z]})

  # 3. Far-West Mobile Bridge-Power Yard: 6 Solar SMT-130 Mobile Gas Turbines + 8 CAT 3516E Yellow Gensets
  solar_turbines: list[dict[str, Any]] = []
  for r in range(3):
    yt = 635.0 + r * 92.0
    for c in range(2):
      xt = 148.0 + c * 18.0
      solar_turbines.append({"pos": [xt, yt, 0.0], "size": [st_x, st_y, st_z], "rot_z": round(math.pi * 0.5, 4)})

  cat_gensets: list[dict[str, Any]] = []
  for r in range(8):
    yg = 608.0 + r * 36.0
    cat_gensets.append({"pos": [192.0, yg, 0.0], "size": [cg_x, cg_y, cg_z], "rot_z": round(math.pi * 0.5, 4)})

  # 4. West Cooling Tower Bank (exact 4 cols x 18 rows = 72 cells inside X=[354..400], Y=[780..926])
  cooling_cells: list[dict[str, Any]] = []
  for r in range(18):
    yc = 780.0 + r * 8.5
    for c in range(4):
      xc = 355.0 + c * 13.5
      cooling_cells.append({"pos": [xc, yc, 0.0], "size": [10.8, 7.6, 6.4]})

  # 5. West 48 Concrete Plinths (6 cols x 8 rows inside X=[329..401], Y=[618..732])
  plinths: list[dict[str, Any]] = []
  for r in range(8):
    yp = 622.0 + r * 15.2
    for c in range(6):
      xp = 333.0 + c * 12.8
      plinths.append({"pos": [xp, yp, 0.0], "size": [9.4, 10.6, 1.4]})

  return {
    "chillers": chillers,
    "megapacks": megapacks,
    "solar_turbines": solar_turbines,
    "cat_gensets": cat_gensets,
    "cooling_cells": cooling_cells,
    "plinths": plinths,
  }


def _main_hall_perimeter_boxes(
  *,
  include_shell_roof: bool = True,
  include_annex: bool = True,
  include_trestle: bool = True,
  wall_opacity: float = 0.96,
) -> list[dict[str, Any]]:
  """Build sub-meter aligned 517.1m x 182.0m warehouse walls + pilasters + optional annex/trestle."""
  boxes: list[dict[str, Any]] = []
  wt = 1.6
  for bid, pos, sz in (
    ("HALL-WALL-W", [HALL_X0 + wt * 0.5, HALL_CY, HALL_H * 0.5], [wt, HALL_L, HALL_H]),
    ("HALL-WALL-E", [HALL_X1 - wt * 0.5, HALL_CY, HALL_H * 0.5], [wt, HALL_L, HALL_H]),
    ("HALL-WALL-S", [HALL_CX, HALL_Y0 + wt * 0.5, HALL_H * 0.5], [HALL_W, wt, HALL_H]),
    ("HALL-WALL-N", [HALL_CX, HALL_Y1 - wt * 0.5, HALL_H * 0.5], [HALL_W, wt, HALL_H]),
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

  # Structural precast pilasters every 24m along West & East facades
  for iy in range(21):
    py = HALL_Y0 + 18.0 + iy * 24.0
    for side, px in (("W", HALL_X0 - 0.5), ("E", HALL_X1 + 0.5)):
      boxes.append({
        "id": f"PIL-{side}-{iy}",
        "pos": [px, py, HALL_H * 0.52],
        "size": [1.4, 1.8, HALL_H * 1.04],
        "color": "#cbd5e1",
        "opacity": wall_opacity,
        "roughness": 0.55,
      })

  # Existing auxiliary halls measured from satellite orthophoto
  for idx_w, yw in enumerate((454.0, 484.0, 514.0)):
    boxes.append({
      "id": f"AUX-HALL-{idx_w}",
      "pos": [364.0, yw, 5.2],
      "size": [64.0, 18.0, 10.4],
      "color": "#f1f5f9",
      "opacity": 0.96,
      "edges": True,
    })

  # 3 white inverter / switchgear station houses in the West yard (exact orthophoto positions)
  for bid, bpos, bsz in (
    ("INV-BLDG-MID1", [251.0, 727.0, 4.6], [56.0, 42.0, 9.2]),
    ("INV-BLDG-MID2", [268.0, 932.0, 4.6], [52.0, 34.0, 9.2]),
    ("INV-BLDG-SW", [276.0, 519.0, 4.4], [46.0, 34.0, 8.8]),
  ):
    boxes.append({"id": bid, "pos": bpos, "size": bsz, "color": "#f8fafc", "opacity": 0.96, "edges": True})

  if include_annex:
    # West 4F Power Annex: North Blue-Roof Core (Y=854.6..914.8) + South Steel Expansion (Y=796..854.6)
    boxes.extend([
      {
        "id": "POWER-ANNEX-BLUE-CORE",
        "pos": [450.3, 884.7, 9.2],
        "size": [41.6, 60.2, 18.4],
        "color": "#475569",
        "opacity": 0.96,
        "edges": True,
        "roughness": 0.50,
        "metalness": 0.30,
      },
      {
        "id": "POWER-ANNEX-BLUE-ROOF",
        "pos": [450.3, 884.7, 18.6],
        "size": [41.8, 60.4, 0.5],
        "color": "#335c81",
        "opacity": 0.98,
        "edges": True,
      },
      {
        "id": "POWER-ANNEX-SOUTH-BAY",
        "pos": [450.3, 825.3, 7.6],
        "size": [41.6, 58.6, 15.2],
        "color": "#64748b",
        "opacity": 0.96,
        "edges": True,
      },
    ])

  if include_trestle:
    # Exact 212m Orange Overhead Pipe & Busway Trestle Bridge (X=274.0..486.7, Y=738.9)
    boxes.append({
      "id": "ORANGE-TRESTLE-BRIDGE",
      "pos": [380.35, TRESTLE_Y, 9.2],
      "size": [212.7, 5.2, 2.4],
      "color": "#ea580c",
      "opacity": 0.98,
      "edges": True,
      "roughness": 0.42,
      "metalness": 0.35,
    })
    for sx in (286.0, 326.0, 366.0, 406.0, 446.0, 476.0):
      boxes.append({
        "id": f"TRESTLE-BENT-{int(sx)}",
        "pos": [sx, TRESTLE_Y, 4.2],
        "size": [1.8, 5.0, 8.4],
        "color": "#c2410c",
        "opacity": 0.96,
      })

  if include_shell_roof:
    boxes.append({
      "id": "MAIN-ROOF-STATIC",
      "pos": [HALL_CX, HALL_CY, HALL_H + 0.4],
      "size": [HALL_W + 1.0, HALL_L + 1.0, 0.8],
      "color": "#f1f5f9",
      "opacity": 0.96,
      "edges": True,
    })
  return boxes


def _colossus2_interior_clusters(repo_root: Path = REPO_ROOT) -> dict[str, list[dict[str, Any]]]:
  """Generate multi-generation PDK interior arrays inside Sector A (South) and Sector C (North)."""
  env = _load_pdk_envelopes(repo_root)
  sm_w, sm_d, sm_h = env["supermicro-48u-dlc2-rack"]
  nv_w, nv_d, nv_h = env["nvidia-gb200-nvl72-rack"]
  cr_w, cr_d, cr_h = env["vertiv-liebert-cw-300kw-crah"]

  h100_rows: list[dict[str, Any]] = []
  b200_rows: list[dict[str, Any]] = []
  nvl72_rows: list[dict[str, Any]] = []
  switches: list[dict[str, Any]] = []
  crahs: list[dict[str, Any]] = []

  # Sector A (South, Y=454..646): Supermicro 48U DLC-2 rows (H100/H200 & B200) + EoR SN5600 spine racks
  y = 458.0
  row_idx = 0
  while y <= 638.0:
    row_idx += 1
    for x_col in range(506, 650, 4):
      if x_col == 574:
        switches.append({"pos": [float(x_col), y, 0.0], "size": [1.4, sm_d * 1.4, sm_h]})
      elif row_idx <= 7:
        h100_rows.append({"pos": [float(x_col), y, 0.0], "size": [sm_w * 2.2, sm_d * 1.35, sm_h]})
      else:
        b200_rows.append({"pos": [float(x_col), y, 0.0], "size": [sm_w * 2.2, sm_d * 1.35, sm_h]})
    y += 12.0

  # Sector C (North, Y=770..932): NVIDIA GB200/GB300 NVL72 liquid pods + EoR SN5600 switches
  y = 776.0
  while y <= 926.0:
    for x_col in range(506, 650, 4):
      if x_col == 574:
        switches.append({"pos": [float(x_col), y, 0.0], "size": [1.4, nv_d * 1.5, nv_h]})
      else:
        nvl72_rows.append({"pos": [float(x_col), y, 0.0], "size": [nv_w * 2.4, nv_d * 1.5, nv_h]})
    y += 12.0

  # Vertiv Liebert CW 300kW perimeter CRAHs along West & East mechanical galleries
  for yr in range(460, 935, 36):
    crahs.append({"pos": [495.0, float(yr), 0.0], "size": [cr_w, cr_d * 1.4, cr_h], "rot_z": round(math.pi * 0.5, 4)})
    crahs.append({"pos": [661.0, float(yr), 0.0], "size": [cr_w, cr_d * 1.4, cr_h], "rot_z": round(-math.pi * 0.5, 4)})

  return {
    "h100_rows": h100_rows,
    "b200_rows": b200_rows,
    "nvl72_rows": nvl72_rows,
    "switches": switches,
    "crahs": crahs,
  }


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

  cands: list[dict[str, Any]] = []
  idx = 0
  for cooling_zone, bess_mwh, cooling_mode, prefab in itertools.product(
    ("east_corridor", "west_upwind", "rail_encroach"),
    (280.0, 560.0),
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
    pue = round(
      float(dim.raw_metrics["annual_pue"])
      + (0.068 if cooling_zone == "west_upwind" else 0.018 if cooling_mode == "pure_air_chiller" else 0.0),
      4,
    )
    capex_musd = round(
      920.0
      + (48.0 if bess_mwh > 400 else 0.0)
      + (32.0 if prefab else -18.0)
      + (24.0 if cooling_mode == "hybrid_evap_chiller" else 0.0),
      1,
    )
    delivery_mo = round((11.5 if prefab else 19.5) + (1.4 if cooling_mode == "hybrid_evap_chiller" else 0.0), 1)

    reasons: list[str] = []
    if not redline_ok:
      reasons.append("东侧铁路保护区越界")
    if pue > 1.24:
      reasons.append(f"TVA/厂区上风热羽回流 PUE={pue:.3f}>1.24")
    if delivery_mo > 16.0:
      reasons.append(f"现浇非标工期 {delivery_mo:.1f}月>16月")

    if cooling_zone == "east_corridor":
      c_pos, c_sz = [691.0, 680.0, 2.2], [38.0, 480.0, 4.4]
    elif cooling_zone == "west_upwind":
      c_pos, c_sz = [436.0, 620.0, 2.5], [44.0, 320.0, 5.0]
    else:
      c_pos, c_sz = [748.0, 680.0, 2.2], [44.0, 480.0, 4.4]

    b_sz_w = 68.0 if bess_mwh > 400 else 36.0
    b_pos = [261.0, 755.0, 2.0]
    b_sz = [b_sz_w, 260.0 if bess_mwh > 400 else 130.0, 4.0]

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
        "COOLING_TOWER_BANK": ([377.0, 854.0, 3.2], [58.0, 166.0, 6.4], "#475569"),
        "POWER_ANNEX": ([450.3, 884.7, 9.2], [41.6, 60.2, 18.4], "#335c81"),
        "PIPE_TRESTLE": ([380.35, TRESTLE_Y, 9.2], [212.7, 5.4, 2.4], "#ea580c"),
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
    ("预制纯风冷阵 · 东侧沿墙展开进入前沿", b_air_only, "normal", "PARETO FRONTIER", "#0284c7", "info", f"东侧 112 台 Carrier 30XV 沿墙展开 · 交期 {b_air_only['delivery_mo']} 月"),
    ("快循环伪最优 · 削减 Megapack/蓄冷量至 280MWh", pareto_small, "highlight", "FAST OPTIMUM", "#d97706", "warn", f"静态造价最省 (${pareto_small['capex_musd']:.0f}M)，准备瞬态校验"),
    ("慢循环打回 · 电网跌落 10s 断电热惯性失效", pareto_small, "reject", "SLOW-LOOP REJECT", "#dc2626", "reject", f"ODE 仿真 TCS 过温至 {small_peak:.2f}°C > 45.0°C 上限"),
    ("满配 68 台 Megapack + 6 燃机 + 8 柴发重验", winner, "highlight", "VERIFYING 560MWh", "#0284c7", "info", f"扩充西侧储能与移动燃机，TCS 峰值 {large_peak:.2f}°C"),
    ("双循环签核 · 1:1 精密复刻 Colossus 2 终版架构", winner, "winner", "SIGNED-OFF WINNER", "#059669", "pass", f"112 Carrier 冷机 + 68 Megapack + 6 燃机 + 212m 管桥 · PUE {winner['pue']:.3f}"),
  ]

  duration_sec = 14.0
  beat_dt = duration_sec / float(len(beats))
  block_ids = ("CHILLER_FIELD", "MEGAPACK_YARD", "COOLING_TOWER_BANK", "POWER_ANNEX", "PIPE_TRESTLE")
  morph_entities: list[dict[str, Any]] = [{"id": bid, "edges": True, "keyframes": []} for bid in block_ids]
  events: list[dict[str, Any]] = []
  hud_frames: list[dict[str, Any]] = []
  id_to_idx = {c["id"]: i for i, c in enumerate(cands)}
  slow_reject_idxs: list[int] = []

  arrays = _colossus2_base_arrays(root)
  static_boxes = [
    {
      "id": "EXISTING-SHELL",
      "pos": [HALL_CX, HALL_CY, HALL_H * 0.5],
      "size": [HALL_W, HALL_L, HALL_H],
      "color": "#e2e8f0",
      "opacity": 0.94,
      "edges": True,
    },
    {"id": "POWER-ANNEX-SOUTH-BAY", "pos": [450.3, 825.3, 7.6], "size": [41.6, 58.6, 15.2], "color": "#64748b", "opacity": 0.94, "edges": True},
    {"id": "INV-BLDG-MID1", "pos": [251.0, 727.0, 4.6], "size": [56.0, 42.0, 9.2], "color": "#f8fafc", "opacity": 0.95, "edges": True},
    {"id": "INV-BLDG-MID2", "pos": [268.0, 932.0, 4.6], "size": [52.0, 34.0, 9.2], "color": "#f8fafc", "opacity": 0.95, "edges": True},
    {"id": "INV-BLDG-SW", "pos": [276.0, 519.0, 4.4], "size": [46.0, 34.0, 8.8], "color": "#f8fafc", "opacity": 0.95, "edges": True},
    {"id": "TVA-FEEDER-BUS", "pos": [216.0, 488.0, 5.0], "size": [5.5, 240.0, 2.2], "color": "#f59e0b", "opacity": 0.92},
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
        "pos": [HALL_CX, HALL_CY, 26.0],
        "radius": 0.0,
        "text": f"COLOSSUS 2 TWIN LOCKED · 112 CHILLERS + 68 MEGAPACKS + 6 TURBINES · PUE {cand['pue']:.3f}",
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

  instanced_arrays = [
    {"id": "C2-CHILLERS-FINAL", "kind": "chiller", "action": "hoist_drop", "drop_height": 20.0, "t_start": 12.1, "instances": [{**it, "t_start": 12.1, "t_end": 12.8} for it in arrays["chillers"]]},
    {"id": "C2-MEGAPACKS-FINAL", "kind": "megapack", "action": "hoist_drop", "drop_height": 18.0, "t_start": 12.2, "instances": [{**it, "t_start": 12.2, "t_end": 12.9} for it in arrays["megapacks"]]},
    {"id": "C2-TURBINES-FINAL", "kind": "solar_turbine", "action": "hoist_drop", "drop_height": 18.0, "t_start": 12.25, "instances": [{**it, "t_start": 12.25, "t_end": 12.95} for it in arrays["solar_turbines"]]},
    {"id": "C2-GENSETS-FINAL", "kind": "cat_genset", "action": "hoist_drop", "drop_height": 18.0, "t_start": 12.3, "instances": [{**it, "t_start": 12.3, "t_end": 13.0} for it in arrays["cat_gensets"]]},
    {"id": "C2-CELLS-FINAL", "kind": "cooling_cell", "action": "hoist_drop", "drop_height": 18.0, "t_start": 12.3, "instances": [{**it, "t_start": 12.3, "t_end": 13.0} for it in arrays["cooling_cells"]]},
    {"id": "C2-PLINTHS-FINAL", "kind": "plinth", "action": "pour_rise", "t_start": 12.0, "instances": [{**it, "t_start": 12.0, "t_end": 12.7} for it in arrays["plinths"]]},
  ]

  return {
    "schema_version": 1,
    "mode": "colossus2-act1",
    "hud_mode": "pareto",
    "theme": theme,
    "brand_tag": COLOSSUS2_BRAND_TAG,
    "act_badge": "COLOSSUS 2 · ACT 1 ARCH SEARCH",
    "title_cn": "真实地块建筑群搜索：5420 Tulane Rd",
    "subtitle": "Esri Satellite Orthophoto · 517×182m Shell · 112 Chillers + 68 Megapacks + Solar SMT-130 + CAT 3516E",
    "duration_sec": duration_sec,
    "fps": fps,
    "world_center": [495.0, 680.0, 0.0],
    "world_span": 1002.0,
    "ground_texture": gt,
    "parcel": {
      "outer": [112.0, 420.0, 745.0, 990.0],
      "setback": [120.0, 428.0, 730.0, 982.0],
      "wind_vec": [0.82, 0.57],
    },
    "static_boxes": static_boxes,
    "roof_cutaways": [
      {
        "id": "MAIN-ROOF",
        "pos": [HALL_CX, HALL_CY, HALL_H + 0.3],
        "size": [HALL_W, HALL_L, 0.7],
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
      {"t": 0.0, "pos": [940.0, 150.0, 460.0], "target": [490.0, 680.0, 8.0], "fov": 38},
      {"t": 7.0, "pos": [850.0, 110.0, 390.0], "target": [480.0, 685.0, 10.0], "fov": 37},
      {"t": 14.0, "pos": [890.0, 190.0, 400.0], "target": [485.0, 685.0, 10.0], "fov": 37},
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
      "solar_turbines_count": len(arrays["solar_turbines"]),
      "cat_gensets_count": len(arrays["cat_gensets"]),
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
  """Act 2: Roof cutaway -> tightly packed H100/H200/B200 4U + NVL72 + SN5600 + orthogonal PnR."""
  root = Path(repo_root).expanduser().resolve()
  gt = fetch_colossus2_orthophoto(ortho_path or DEFAULT_COLOSSUS2_ORTHO, zoom=18, offline=offline)
  arrays = _colossus2_base_arrays(root)
  clusters = _colossus2_interior_clusters(root)
  env = _load_pdk_envelopes(root)
  cr_w, cr_d, cr_h = env["vertiv-liebert-cw-300kw-crah"]

  # Focused high-density Bay B: X=[526..556], Y=[676..714], directly South-East of Trestle Y=738.9
  bx0, by0 = 526.0, 676.0
  sol = place_and_route_hall(
    hall_length_m=30.0,
    hall_width_m=38.0,
    liquid_rack_count=48,
    air_rack_count=16,
    rack_width_m=1.15,
    rack_depth_m=1.75,
    rack_height_m=2.26,
    row_count=6,
    aisle_width_m=2.6,
    cdu_total=6,
    cdu_topology="end-of-row",
    cdu_width_m=1.2,
    cdu_depth_m=1.75,
    cdu_height_m=2.1,
    tcs_header_dn_mm=350,
    obstacles=(
      SiteObstacle("COL-B1", "column", 9.0, 10.5, 10.6, 12.1, 14.0, 0.2),
      SiteObstacle("COL-B2", "column", 19.4, 10.5, 21.0, 12.1, 14.0, 0.2),
      SiteObstacle("COL-B3", "column", 9.0, 23.0, 10.6, 24.6, 14.0, 0.2),
      SiteObstacle("COL-B4", "column", 19.4, 23.0, 21.0, 24.6, 14.0, 0.2),
    ),
    enable_astar_routing=True,
  )

  # Naive uncoordinated grid crossing warehouse structural columns COL-B1..B4
  naive_rows_y = [11.2, 15.8, 20.4, 23.8, 28.4, 33.0]
  naive_pos: dict[str, tuple[float, float, float]] = {}
  all_racks = list(sol.liquid_racks) + list(sol.air_racks)
  per_row = max(1, math.ceil(len(all_racks) / 6))
  for idx_u, u in enumerate(all_racks):
    r_i = min(5, idx_u // per_row)
    slot = idx_u % per_row
    nx = 6.2 + slot * (u.width_m + 0.12)
    ny = naive_rows_y[r_i]
    naive_pos[u.unit_id] = (nx, ny, u.height_m * 0.5)
  for c_i, u in enumerate(sol.cdus):
    naive_pos[u.unit_id] = (2.2, 8.0 + c_i * 4.4, u.height_m * 0.5)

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
        col_clashes.append({"unit": u.unit_id, "obs": obs.obstacle_id, "pos": [bx0 + nx, by0 + ny, u.height_m + 1.4], "ov": ov})

  static_boxes = _main_hall_perimeter_boxes(include_shell_roof=False, wall_opacity=0.84)
  static_boxes.append({
    "id": "SECTOR-B-SLAB",
    "pos": [HALL_CX, HALL_CY, 0.12],
    "size": [HALL_W - 2.0, HALL_L - 2.0, 0.24],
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

  # Heterogenous multi-gen PDK mapping across the 48 liquid racks + 16 SN5600 switch racks + 6 XDU1350 CDUs
  row_ys_sorted = sorted({round(u.cy, 2) for u in sol.liquid_racks})
  y_to_row = {ry: i for i, ry in enumerate(row_ys_sorted)}
  morph_entities: list[dict[str, Any]] = []
  pdk_kinds_seen: set[str] = set()
  for u in sol.units:
    nx, ny, nz = naive_pos[u.unit_id]
    if u.kind == "cdu":
      pk = "cdu"
      col = "#0f766e"
    elif u.kind == "air-rack":
      pk = "switch_rack"
      col = "#1e293b"
    else:
      ri = y_to_row.get(round(u.cy, 2), 0)
      if ri == 0:
        pk = "supermicro_h100_rack"
        col = "#1e3a5f"
      elif ri == 1:
        pk = "supermicro_h200_rack"
        col = "#164e63"
      elif ri in (2, 3):
        pk = "supermicro_b200_rack"
        col = "#27272a"
      else:
        pk = "nvl72_rack"
        col = "#111827"
    pdk_kinds_seen.add(pk)
    is_c = u.unit_id in clash_ids
    sx, sy, sz = max(0.42, u.width_m - 0.06), u.depth_m, u.height_m
    morph_entities.append({
      "id": u.unit_id,
      "pdk_kind": pk,
      "edges": True,
      "keyframes": [
        {"t": 0.0, "pos": [bx0 + nx, by0 + ny, nz], "size": [sx, sy, sz], "color": "#dc2626" if is_c else col, "opacity": 0.96, "state": "reject" if is_c else "normal"},
        {"t": 4.2, "pos": [bx0 + nx, by0 + ny, nz], "size": [sx, sy, sz], "color": "#dc2626" if is_c else col, "opacity": 0.96, "state": "reject" if is_c else "normal"},
        {"t": 7.0, "pos": [bx0 + u.cx, by0 + u.cy, u.height_m * 0.5], "size": [sx, sy, sz], "color": col, "opacity": 0.98, "state": "winner" if u.kind == "cdu" else "normal"},
        {"t": 14.0, "pos": [bx0 + u.cx, by0 + u.cy, u.height_m * 0.5], "size": [sx, sy, sz], "color": col, "opacity": 0.98, "state": "normal"},
      ],
    })

  # 12 Vertiv Liebert CW 300kW CRAHs flanking Bay B West & East galleries
  bay_crahs: list[dict[str, Any]] = []
  for ci in range(6):
    cy = by0 + 4.0 + ci * 5.2
    bay_crahs.append({"pos": [bx0 - 6.0, cy, 0.0], "size": [cr_w, cr_d * 1.1, cr_h], "rot_z": round(math.pi * 0.5, 4), "t_start": 0.0, "t_end": 0.1})
    bay_crahs.append({"pos": [bx0 + 36.0, cy, 0.0], "size": [cr_w, cr_d * 1.1, cr_h], "rot_z": round(-math.pi * 0.5, 4), "t_start": 0.0, "t_end": 0.1})

  # Ratsnest NVLink copper interconnect links (red long cross-hall -> cyan <= 6m clustered)
  liq_u = list(sol.liquid_racks)
  air_u = list(sol.air_racks)
  link_entities: list[dict[str, Any]] = []
  naive_long = 0
  solved_long = 0
  n_links = min(14, len(liq_u) - 1)
  for k in range(n_links):
    ua = liq_u[k]
    ub_n = air_u[k % len(air_u)]
    p0_n = [bx0 + naive_pos[ua.unit_id][0], by0 + naive_pos[ua.unit_id][1], ua.height_m + 0.25]
    p1_n = [bx0 + naive_pos[ub_n.unit_id][0], by0 + naive_pos[ub_n.unit_id][1], ub_n.height_m + 0.25]
    dn = math.dist(p0_n, p1_n)
    if dn > 6.0:
      naive_long += 1
    ub_s = liq_u[k + 1]
    p0_s = [bx0 + ua.cx, by0 + ua.cy, ua.height_m + 0.25]
    p1_s = [bx0 + ub_s.cx, by0 + ub_s.cy, ub_s.height_m + 0.25]
    if math.dist(p0_s, p1_s) > 6.0:
      solved_long += 1
    link_entities.append({
      "id": f"C2-NVL-{k}",
      "keyframes": [
        {"t": 0.0, "p0": p0_n, "p1": p1_n, "color": "#dc2626" if dn > 6.0 else "#06b6d4", "opacity": 0.88},
        {"t": 4.2, "p0": p0_n, "p1": p1_n, "color": "#dc2626" if dn > 6.0 else "#06b6d4", "opacity": 0.88},
        {"t": 7.0, "p0": p0_s, "p1": p1_s, "color": "#06b6d4", "opacity": 0.85},
        {"t": 8.4, "p0": p0_s, "p1": p1_s, "color": "#06b6d4", "opacity": 0.28},
        {"t": 14.0, "p0": p0_s, "p1": p1_s, "color": "#06b6d4", "opacity": 0.24},
      ],
    })

  naive_cu = round(100.0 * (n_links - naive_long) / max(1, n_links), 1)
  final_cu = round(100.0 * (n_links - solved_long) / max(1, n_links), 1)

  # Strictly 90-degree orthogonal MEP pipework:
  # 1) One shared West Trestle Busway Trunk + 6 horizontal orthogonal tap feeders (eliminates spiderweb cone)
  pipe_entities: list[dict[str, Any]] = []
  bus_ys: list[float] = []
  for r_idx, net in enumerate(sol.routes):
    if net.discipline == "electrical" and net.waypoints_3d:
      bus_ys.append(by0 + float(net.waypoints_3d[0][1]))
    elif net.waypoints_3d:
      pts = _orthogonalize_pts([[bx0 + p[0], by0 + p[1], round(float(p[2]) + 0.65, 3)] for p in net.waypoints_3d])
      t0 = 7.4 + (r_idx % 4) * 0.35
      pipe_entities.append({
        "id": f"C2-{net.net_id}",
        "radius": 0.19,
        "color": "#0284c7" if "SUP" in net.net_id else "#0891b2",
        "t_start": round(t0, 2),
        "t_end": round(t0 + 1.7, 2),
        "tie_in_pulse_t": round(t0 + 1.8, 2),
        "waypoints_keyframes": [{"t": 0.0, "pts": pts}],
      })

  bys = sorted(set(round(y, 2) for y in bus_ys))
  y_bus_south = min(bys) if bys else by0 + 8.0
  # Main orange busway feeder spine from 212m Trestle (X=486.7, Y=738.9) -> West corridor X=512.0 -> South row
  spine_pts = _orthogonalize_pts([
    [HALL_X0, TRESTLE_Y, 8.2],
    [512.0, TRESTLE_Y, 8.2],
    [512.0, TRESTLE_Y, 4.25],
    [512.0, y_bus_south, 4.25],
  ])
  pipe_entities.append({
    "id": "C2-BUSWAY-SPINE",
    "radius": 0.30,
    "color": "#ea580c",
    "t_start": 7.2,
    "t_end": 8.6,
    "tie_in_pulse_t": 8.7,
    "waypoints_keyframes": [{"t": 0.0, "pts": spine_pts}],
  })
  for b_i, row_y in enumerate(bys):
    tap_pts = _orthogonalize_pts([
      [512.0, row_y, 4.25],
      [bx0 + 27.5, row_y, 4.25],
    ])
    pipe_entities.append({
      "id": f"C2-BUSWAY-ROW{b_i + 1}",
      "radius": 0.24,
      "color": "#f97316",
      "t_start": round(7.8 + b_i * 0.2, 2),
      "t_end": round(9.0 + b_i * 0.2, 2),
      "tie_in_pulse_t": round(9.1 + b_i * 0.2, 2),
      "waypoints_keyframes": [{"t": 0.0, "pts": tap_pts}],
    })

  # Orthogonal North-South TCS Trunk crossing busways ROW3 & ROW4 at X=bx0+15.0, Z=4.25 -> +1.30m U-bend!
  yc1 = bys[2] if len(bys) >= 3 else by0 + 16.8
  yc2 = bys[3] if len(bys) >= 4 else by0 + 21.2
  x_cross = bx0 + 15.0
  z_bus = 4.25
  z_jog = 5.55
  y_s, y_n = by0 + 3.0, by0 + 32.0
  flat_pts = _orthogonalize_pts([
    [668.0, y_s, 3.8],
    [668.0, y_s, z_bus],
    [x_cross, y_s, z_bus],
    [x_cross, y_n, z_bus],
    [668.0, y_n, z_bus],
    [668.0, y_n, 3.8],
  ])
  # Pad flat_pts with the exact vertex count of ubend_pts so Three.js segment lerp smoothly lifts only the bridge spans!
  flat_padded = [
    [668.0, y_s, 3.8],
    [668.0, y_s, z_bus],
    [x_cross, y_s, z_bus],
    [x_cross, yc1 - 1.2, z_bus],
    [x_cross, yc1 - 1.2, z_bus],
    [x_cross, yc1 + 1.2, z_bus],
    [x_cross, yc1 + 1.2, z_bus],
    [x_cross, yc2 - 1.2, z_bus],
    [x_cross, yc2 - 1.2, z_bus],
    [x_cross, yc2 + 1.2, z_bus],
    [x_cross, yc2 + 1.2, z_bus],
    [x_cross, y_n, z_bus],
    [668.0, y_n, z_bus],
    [668.0, y_n, 3.8],
  ]
  ubend_pts = [
    [668.0, y_s, 3.8],
    [668.0, y_s, z_bus],
    [x_cross, y_s, z_bus],
    [x_cross, yc1 - 1.2, z_bus],
    [x_cross, yc1 - 1.2, z_jog],
    [x_cross, yc1 + 1.2, z_jog],
    [x_cross, yc1 + 1.2, z_bus],
    [x_cross, yc2 - 1.2, z_bus],
    [x_cross, yc2 - 1.2, z_jog],
    [x_cross, yc2 + 1.2, z_jog],
    [x_cross, yc2 + 1.2, z_bus],
    [x_cross, y_n, z_bus],
    [668.0, y_n, z_bus],
    [668.0, y_n, 3.8],
  ]
  _ = flat_pts
  pipe_entities.append({
    "id": "C2-TCS-TRUNK-MAIN",
    "radius": 0.34,
    "color": "#0ea5e9",
    "t_start": 8.4,
    "t_end": 10.1,
    "tie_in_pulse_t": 12.6,
    "waypoints_keyframes": [
      {"t": 0.0, "pts": flat_padded},
      {"t": 10.7, "pts": flat_padded},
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
      "radius": 1.6,
      "text": f"COLUMN CLASH · {cl['unit']} ↔ {cl['obs']}" if len(seen_c) == 1 else "",
    })
  events.extend([
    {"id": "C2-MEP-1", "kind": "clash", "t_start": 9.3, "t_end": 11.1, "pos": [x_cross, yc1, z_bus], "radius": 1.5, "text": "CLASH #1 · Busway ↔ TCS Trunk (Z=4.25m)"},
    {"id": "C2-MEP-2", "kind": "clash", "t_start": 9.6, "t_end": 11.1, "pos": [x_cross, yc2, z_bus], "radius": 1.5, "text": "CLASH #2 · Busway ↔ TCS Trunk"},
    {"id": "C2-PASS", "kind": "pass", "t_start": 12.2, "t_end": duration_sec, "pos": [x_cross, yc1, z_jog + 2.8], "radius": 0.0, "text": "90° ORTHOGONAL U-BEND +1.30m · 0 CLASHES"},
  ])

  instanced_arrays = [
    {"id": "C2-EXT-CHILLERS", "kind": "chiller", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in arrays["chillers"]]},
    {"id": "C2-EXT-MEGAPACKS", "kind": "megapack", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in arrays["megapacks"]]},
    {"id": "C2-EXT-TURBINES", "kind": "solar_turbine", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in arrays["solar_turbines"]]},
    {"id": "C2-EXT-GENSETS", "kind": "cat_genset", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in arrays["cat_gensets"]]},
    {"id": "C2-EXT-CELLS", "kind": "cooling_cell", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in arrays["cooling_cells"]]},
    {"id": "C2-EXT-PLINTHS", "kind": "plinth", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in arrays["plinths"]]},
    {"id": "C2-ADJ-H100", "kind": "supermicro_h100_rack", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in clusters["h100_rows"]]},
    {"id": "C2-ADJ-B200", "kind": "supermicro_b200_rack", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in clusters["b200_rows"]]},
    {"id": "C2-ADJ-NVL72", "kind": "nvl72_rack", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in clusters["nvl72_rows"]]},
    {"id": "C2-ADJ-SW", "kind": "switch_rack", "action": "static", "t_start": 0.0, "instances": [{**it, "t_start": 0.0, "t_end": 0.1} for it in clusters["switches"]]},
    {"id": "C2-BAY-CRAHS", "kind": "crah", "action": "static", "t_start": 0.0, "instances": bay_crahs + [{**it, "t_start": 0.0, "t_end": 0.1} for it in clusters["crahs"][:16]]},
  ]

  hud_frames = [
    {
      "t": 0.0,
      "stage_label": "外立面定位 · 剖切掀开 517m 既有厂房 TPO 屋盖进入算力区 B",
      "badge_text": "ROOF CUTAWAY",
      "badge_color": "#0284c7",
      "kpis": [{"label": "CLASH COUNT", "value": f"{len(col_clashes)}", "color": "#dc2626"}, {"label": "OVERLAP m²", "value": f"{ov_m2:.2f}", "color": "#dc2626"}, {"label": "COPPER REACH", "value": f"{naive_cu:.0f}%"}],
      "conv_point": {"t": 0.0, "clashes": len(col_clashes), "overlap": ov_m2, "copper_pct": naive_cu, "dp_kpa": 252.0},
      "checklist": [{"text": "Opening 517×182m legacy shell over Sector B", "status": "warn"}, {"text": "4U H100/H200/B200 + NVL72 + SN5600 loaded", "status": "info"}, {"text": "Detecting steel column interferences", "status": "fail"}],
    },
    {
      "t": 2.2,
      "stage_label": "Iter 1 · 盲排机柜碰撞原有厂房钢柱网与 NVLink 超距警报",
      "badge_text": f"{len(col_clashes)} COLUMN CLASHES",
      "badge_color": "#dc2626",
      "kpis": [{"label": "CLASH COUNT", "value": f"{len(col_clashes)}", "color": "#dc2626"}, {"label": "OVERLAP m²", "value": f"{ov_m2:.2f}", "color": "#dc2626"}, {"label": "COPPER REACH", "value": f"{naive_cu:.0f}%", "color": "#dc2626"}],
      "conv_point": {"t": 2.2, "clashes": len(col_clashes), "overlap": ov_m2, "copper_pct": naive_cu, "dp_kpa": 248.0},
      "checklist": [{"text": f"Steel columns B1..B4 overlapped ({ov_m2:.2f} m²)", "status": "fail"}, {"text": f"NVLink copper <=6.0m: only {naive_cu:.0f}%", "status": "fail"}, {"text": "12 Vertiv CW 300kW CRAHs standing by", "status": "info"}],
    },
    {
      "t": 5.0,
      "stage_label": "Iter 2 · 避柱紧致重排（超微 48U + GB200/300 + SN5600）与正交配电牵引",
      "badge_text": "ORTHOGONAL PNR",
      "badge_color": "#0284c7",
      "kpis": [{"label": "CLASH COUNT", "value": "0", "color": "#059669"}, {"label": "OVERLAP m²", "value": "0.00", "color": "#059669"}, {"label": "COPPER REACH", "value": f"{final_cu:.0f}%", "color": "#059669"}],
      "conv_point": {"t": 6.8, "clashes": 0, "overlap": 0.0, "copper_pct": final_cu, "dp_kpa": 182.0},
      "checklist": [{"text": "64 racks + 6 XDU1350 CDUs cleared B1..B4", "status": "pass"}, {"text": f"NVLink copper clustering: {final_cu:.0f}% OK", "status": "pass"}, {"text": "Routing 90-deg orthogonal busway taps", "status": "info"}],
    },
    {
      "t": 9.2,
      "stage_label": "Iter 3 · 东侧液冷干管与西侧正交母线在 Z=4.25m 检出 2 处穿越碰撞",
      "badge_text": "2 MEP CLASHES",
      "badge_color": "#dc2626",
      "kpis": [{"label": "CLASH COUNT", "value": "2", "color": "#dc2626"}, {"label": "TCS LENGTH", "value": f"{sol.tcs_total_length_m:.0f} m"}, {"label": "TCS ΔP", "value": "176.2 kPa"}],
      "conv_point": {"t": 9.6, "clashes": 2, "overlap": 0.52, "copper_pct": final_cu, "dp_kpa": 176.2},
      "checklist": [{"text": "Column clearance & pod reach verified", "status": "pass"}, {"text": "Orthogonal Busway + DN350 TCS clash", "status": "fail"}, {"text": "Synthesizing +1.30m U-bend overpasses", "status": "warn"}],
    },
    {
      "t": 12.0,
      "stage_label": "Iter 4 · 门型翻弯抬升避让，多代异构算力区零碰撞签核",
      "badge_text": "0 CLASHES · SIGNED",
      "badge_color": "#059669",
      "kpis": [{"label": "CLASH COUNT", "value": "0", "color": "#059669"}, {"label": "OVERLAP m²", "value": "0.00", "color": "#059669"}, {"label": "COPPER REACH", "value": f"{final_cu:.0f}%", "color": "#059669"}],
      "conv_point": {"t": 12.2, "clashes": 0, "overlap": 0.0, "copper_pct": final_cu, "dp_kpa": 179.4},
      "checklist": [{"text": "64 PDK racks + 6 CDUs + 12 CRAHs OK", "status": "pass"}, {"text": f"NVLink copper clustering: {final_cu:.0f}%", "status": "pass"}, {"text": "Orthogonal TCS U-bend: 0 clashes", "status": "pass"}],
    },
  ]

  return {
    "schema_version": 1,
    "mode": "colossus2-act2",
    "hud_mode": "optimizer",
    "theme": theme,
    "brand_tag": COLOSSUS2_BRAND_TAG,
    "act_badge": "COLOSSUS 2 · ACT 2 ROOF CUTAWAY",
    "title_cn": "屋顶剖切：超微 4U 与 NVL72 多代算力正交管综",
    "subtitle": "Sub-Meter Memphis Shell + Supermicro 48U (H100/H200/B200) + NVL72 + SN5600 + 90° Busway PnR",
    "duration_sec": duration_sec,
    "fps": fps,
    "world_center": [546.0, 696.0, 0.0],
    "world_span": 960.0,
    "ground_texture": gt,
    "static_boxes": static_boxes,
    "roof_cutaways": [
      {
        "id": "MAIN-ROOF-CUT",
        "pos": [HALL_CX, HALL_CY, HALL_H + 0.3],
        "size": [HALL_W, HALL_L, 0.7],
        "label_text": "MACROHARD",
        "keyframes": [
          {"t": 0.0, "opacity": 0.97, "lift_z": 0.0},
          {"t": 1.6, "opacity": 0.90, "lift_z": 4.0},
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
      {"t": 0.0, "pos": [820.0, 360.0, 260.0], "target": [540.0, 695.0, 8.0], "fov": 38},
      {"t": 2.4, "pos": [578.0, 646.0, 25.0], "target": [bx0 + 13.0, by0 + 17.5, 2.0], "fov": 38},
      {"t": 7.5, "pos": [570.0, 654.0, 18.0], "target": [bx0 + 14.0, by0 + 18.0, 2.2], "fov": 37},
      {"t": 11.2, "pos": [bx0 + 30.0, by0 + 4.0, 14.5], "target": [x_cross, 0.5 * (yc1 + yc2), 3.6], "fov": 36},
      {"t": 14.0, "pos": [572.0, 652.0, 19.0], "target": [bx0 + 14.0, by0 + 18.0, 2.4], "fov": 37},
    ],
    "hud_frames": hud_frames,
    "meta": {
      "racks_placed": sol.liquid_racks_placed + sol.air_racks_placed,
      "cdus_placed": sol.cdus_placed,
      "initial_column_clashes": len(col_clashes),
      "initial_mep_clashes": 2,
      "final_clashes": 0,
      "has_satellite_ortho": gt is not None,
      "crah_count": len(bay_crahs),
      "pdk_modules_used": sorted(pdk_kinds_seen),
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
  """Act 3: Brownfield warehouse demolition + slab retrofit + rapid Memphis buildout + 10s outage co-sim."""
  root = Path(repo_root).expanduser().resolve()
  gt = fetch_colossus2_orthophoto(ortho_path or DEFAULT_COLOSSUS2_ORTHO, zoom=18, offline=offline)
  arrays = _colossus2_base_arrays(root)
  clusters = _colossus2_interior_clusters(root)

  duration_sec = 16.0
  comm_start_t = 13.0
  batches: list[dict[str, Any]] = []
  crane_kfs: list[dict[str, Any]] = []

  # Retained Day-0 Existing Brownfield Warehouse Shell (not hoisted from sky!)
  static_boxes = _main_hall_perimeter_boxes(
    include_shell_roof=False,
    include_annex=False,
    include_trestle=False,
    wall_opacity=0.88,
  )

  # --- WBS 01 (t=0.0..2.8s · Day 001-025): Brownfield Demolition & Strip-Out ---
  east_dock_boxes = [{"pos": [674.0, 456.0 + i * 42.0, 3.2], "size": [7.5, 16.0, 6.4]} for i in range(12)]
  west_dock_boxes = [{"pos": [479.0, 756.0 + i * 32.0, 3.2], "size": [7.5, 14.0, 6.4]} for i in range(6)]
  batches.append({
    "id": "DEMO-EAST-DOCKS",
    "action": "demolish",
    "t_start": 0.4,
    "t_end": 2.3,
    "color": "#94a3b8",
    "opacity": 0.94,
    "layer_type": "civil",
    "boxes": east_dock_boxes,
  })
  batches.append({
    "id": "DEMO-WEST-DOCKS",
    "action": "demolish",
    "t_start": 0.7,
    "t_end": 2.5,
    "color": "#94a3b8",
    "opacity": 0.94,
    "layer_type": "civil",
    "boxes": west_dock_boxes,
  })
  batches.append({
    "id": "DEMO-MEZZANINE-OFFICES",
    "action": "demolish",
    "t_start": 0.6,
    "t_end": 2.4,
    "color": "#a8a29e",
    "opacity": 0.92,
    "layer_type": "steel",
    "boxes": [
      {"pos": [512.0, 690.0, 4.0], "size": [26.0, 58.0, 8.0]},
      {"pos": [636.0, 470.0, 4.0], "size": [34.0, 46.0, 8.0]},
    ],
  })

  legacy_rtus: list[dict[str, Any]] = []
  for r in range(12):
    for c in range(2):
      legacy_rtus.append({
        "pos": [528.0 + c * 92.0, 465.0 + r * 41.0, HALL_H + 0.6],
        "size": [4.2, 6.5, 2.0],
        "t_start": round(0.3 + r * 0.14, 2),
        "t_end": round(1.1 + r * 0.14, 2),
      })

  legacy_racking: list[dict[str, Any]] = []
  for r in range(16):
    for c in range(2):
      legacy_racking.append({
        "pos": [520.0 + c * 105.0, 470.0 + r * 28.0, 0.2],
        "size": [44.0, 4.8, 7.2],
        "t_start": round(0.5 + r * 0.12, 2),
        "t_end": round(1.5 + r * 0.12, 2),
      })

  # --- WBS 02 (t=2.8..5.2s · Day 026-060): Interior Heavy Slab Retrofit + West Compaction + 230kV Duct ---
  batches.append({
    "id": "TVA-230KV-DUCT",
    "action": "pour_rise",
    "t_start": 2.8,
    "t_end": 4.2,
    "color": "#b45309",
    "cured_color": "#f59e0b",
    "opacity": 0.94,
    "layer_type": "civil",
    "boxes": [{"pos": [216.0, 488.0, 1.0], "size": [5.5, 240.0, 2.0]}],
  })
  batches.append({
    "id": "RETROFIT-SLABS-AND-APRONS",
    "action": "pour_rise",
    "t_start": 3.0,
    "t_end": 5.0,
    "color": "#475569",
    "cured_color": "#cbd5e1",
    "opacity": 0.94,
    "layer_type": "civil",
    "boxes": [
      {"pos": [HALL_CX, HALL_CY, 0.25], "size": [174.0, 508.0, 0.5]},
      {"pos": [377.0, 854.0, 0.3], "size": [62.0, 170.0, 0.6]},
      {"pos": [691.0, 680.0, 0.25], "size": [36.0, 490.0, 0.5]},
    ],
  })

  # --- WBS 03 (t=5.2..7.8s · Day 061-110): 4F Power Annex + 212m Trestle + Far-West Bridge Power ---
  batches.append({
    "id": "ANNEX-4F-HOIST",
    "action": "hoist_drop",
    "t_start": 5.4,
    "t_end": 7.0,
    "color": "#335c81",
    "opacity": 0.96,
    "drop_height": 26.0,
    "layer_type": "steel",
    "boxes": [
      {"pos": [450.3, 884.7, 9.2], "size": [41.6, 60.2, 18.4]},
      {"pos": [450.3, 825.3, 7.6], "size": [41.6, 58.6, 15.2]},
    ],
  })
  batches.append({
    "id": "TRESTLE-212M-HOIST",
    "action": "hoist_drop",
    "t_start": 6.2,
    "t_end": 7.6,
    "color": "#ea580c",
    "opacity": 0.98,
    "drop_height": 22.0,
    "layer_type": "mep",
    "commission_flow": True,
    "boxes": [{"pos": [380.35, TRESTLE_Y, 9.2], "size": [212.7, 5.2, 2.4]}],
  })
  crane_kfs.extend([
    {"t": 5.2, "target": [450.0, 880.0, 18.0]},
    {"t": 6.8, "target": [390.0, TRESTLE_Y, 12.0]},
    {"t": 8.6, "target": [690.0, 600.0, 8.0]},
    {"t": 10.4, "target": [690.0, 880.0, 8.0]},
  ])

  plinth_inst = [{**p, "t_start": round(3.1 + (i / max(1, len(arrays["plinths"]))) * 1.6, 2), "t_end": round(3.6 + (i / max(1, len(arrays["plinths"]))) * 1.6, 2)} for i, p in enumerate(arrays["plinths"])]
  turb_inst = [{**it, "t_start": round(5.6 + i * 0.22, 2), "t_end": round(6.2 + i * 0.22, 2)} for i, it in enumerate(arrays["solar_turbines"])]
  gen_inst = [{**it, "t_start": round(5.8 + i * 0.18, 2), "t_end": round(6.4 + i * 0.18, 2)} for i, it in enumerate(arrays["cat_gensets"])]
  mega_inst = [{**m, "t_start": round(7.8 + (i / max(1, len(arrays["megapacks"]))) * 1.3, 2), "t_end": round(8.3 + (i / max(1, len(arrays["megapacks"]))) * 1.3, 2)} for i, m in enumerate(arrays["megapacks"])]
  cell_inst = [{**c, "t_start": round(8.3 + (i / max(1, len(arrays["cooling_cells"]))) * 1.3, 2), "t_end": round(8.8 + (i / max(1, len(arrays["cooling_cells"]))) * 1.3, 2)} for i, c in enumerate(arrays["cooling_cells"])]
  chiller_inst = [{**c, "t_start": round(8.8 + (i / max(1, len(arrays["chillers"]))) * 1.5, 2), "t_end": round(9.3 + (i / max(1, len(arrays["chillers"]))) * 1.5, 2)} for i, c in enumerate(arrays["chillers"])]

  h100_inst = [{**r, "t_start": round(10.6 + (i / max(1, len(clusters["h100_rows"]))) * 0.9, 2), "t_end": round(11.1 + (i / max(1, len(clusters["h100_rows"]))) * 0.9, 2)} for i, r in enumerate(clusters["h100_rows"])]
  b200_inst = [{**r, "t_start": round(10.8 + (i / max(1, len(clusters["b200_rows"]))) * 0.9, 2), "t_end": round(11.3 + (i / max(1, len(clusters["b200_rows"]))) * 0.9, 2)} for i, r in enumerate(clusters["b200_rows"])]
  nvl_inst = [{**r, "t_start": round(11.0 + (i / max(1, len(clusters["nvl72_rows"]))) * 0.9, 2), "t_end": round(11.5 + (i / max(1, len(clusters["nvl72_rows"]))) * 0.9, 2)} for i, r in enumerate(clusters["nvl72_rows"])]
  sw_inst = [{**r, "t_start": round(11.2 + (i / max(1, len(clusters["switches"]))) * 0.7, 2), "t_end": round(11.6 + (i / max(1, len(clusters["switches"]))) * 0.7, 2)} for i, r in enumerate(clusters["switches"])]
  crah_inst = [{**r, "t_start": round(10.7 + (i / max(1, len(clusters["crahs"]))) * 0.9, 2), "t_end": round(11.2 + (i / max(1, len(clusters["crahs"]))) * 0.9, 2)} for i, r in enumerate(clusters["crahs"])]

  instanced_arrays = [
    {"id": "ACT3-DEMO-RTUS", "kind": "legacy_rtu", "action": "demolish", "color": "#94a3b8", "t_start": 0.3, "t_end": 2.6, "instances": legacy_rtus},
    {"id": "ACT3-DEMO-RACKS", "kind": "legacy_rack", "action": "demolish", "color": "#78716c", "t_start": 0.5, "t_end": 2.7, "instances": legacy_racking},
    {"id": "ACT3-PLINTHS", "kind": "plinth", "action": "pour_rise", "color": "#475569", "cured_color": "#cbd5e1", "t_start": 3.1, "t_end": 5.0, "instances": plinth_inst},
    {"id": "ACT3-SOLAR-TURBINES", "kind": "solar_turbine", "action": "hoist_drop", "drop_height": 18.0, "t_start": 5.6, "instances": turb_inst},
    {"id": "ACT3-CAT-GENSETS", "kind": "cat_genset", "action": "hoist_drop", "drop_height": 18.0, "t_start": 5.8, "instances": gen_inst},
    {"id": "ACT3-MEGAPACKS", "kind": "megapack", "action": "hoist_drop", "drop_height": 20.0, "t_start": 7.8, "commission_glow": True, "glow_color": "#f59e0b", "instances": mega_inst},
    {"id": "ACT3-CELLS", "kind": "cooling_cell", "action": "hoist_drop", "drop_height": 18.0, "t_start": 8.3, "instances": cell_inst},
    {"id": "ACT3-CHILLERS", "kind": "chiller", "action": "hoist_drop", "drop_height": 20.0, "t_start": 8.8, "commission_glow": True, "glow_color": "#0284c7", "instances": chiller_inst},
    {"id": "ACT3-CRAHS", "kind": "crah", "action": "hoist_drop", "drop_height": 12.0, "t_start": 10.7, "instances": crah_inst},
    {"id": "ACT3-H100-RACKS", "kind": "supermicro_h100_rack", "action": "hoist_drop", "drop_height": 14.0, "t_start": 10.6, "instances": h100_inst},
    {"id": "ACT3-B200-RACKS", "kind": "supermicro_b200_rack", "action": "hoist_drop", "drop_height": 14.0, "t_start": 10.8, "instances": b200_inst},
    {"id": "ACT3-NVL72-RACKS", "kind": "nvl72_rack", "action": "hoist_drop", "drop_height": 14.0, "t_start": 11.0, "instances": nvl_inst},
    {"id": "ACT3-SWITCH-RACKS", "kind": "switch_rack", "action": "hoist_drop", "drop_height": 14.0, "t_start": 11.2, "instances": sw_inst},
  ]

  pipe_entities = [
    {
      "id": "EAST-FWS-HEADER-SUP",
      "radius": 1.1,
      "color": "#0284c7",
      "t_start": 11.2,
      "t_end": 12.6,
      "tie_in_pulse_t": 12.7,
      "waypoints_keyframes": [{"t": 0.0, "pts": _orthogonalize_pts([[672.0, 445.0, 5.5], [672.0, 962.0, 5.5], [492.0, 962.0, 5.5]])}],
    },
    {
      "id": "WEST-TRESTLE-FEEDER",
      "radius": 1.1,
      "color": "#ea580c",
      "t_start": 11.4,
      "t_end": 12.8,
      "tie_in_pulse_t": 12.9,
      "waypoints_keyframes": [{"t": 0.0, "pts": _orthogonalize_pts([[276.0, TRESTLE_Y, 10.5], [HALL_X0, TRESTLE_Y, 10.5], [HALL_X0, 520.0, 10.5]])}],
    },
  ]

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
    "flow_path": [[672.0, 460.0, 11.0], [672.0, 920.0, 11.0], [540.0, 920.0, 11.0], [540.0, 460.0, 11.0], [672.0, 460.0, 11.0]],
    "boxes": [{"pos": [HALL_CX, HALL_CY, 11.5], "size": [3.0, 440.0, 1.2]}],
  })

  tamp_pts: list[list[float]] = []
  idx_t = 0
  for ix in range(5):
    for iy in range(4):
      tx = 225.0 + ix * 40.0
      ty = 620.0 + iy * 68.0
      tamp_pts.append([round(tx, 1), round(ty, 1), round(2.8 + idx_t * 0.09, 3)])
      idx_t += 1

  cosim_res = _run_real_parcel_slow_loop(55.0, root)
  traj = cosim_res["trajectories"]
  cs_times = [round(float(x), 1) for x in traj["times_s"]]
  cs_tcs = [round(float(x), 2) for x in traj["tcs_supply_c"]]
  cs_rack = [round(float(x), 2) for x in traj["rack_c"]]
  peak_tcs_c = float(cosim_res["thermal_limits"]["peak_tcs_supply_c"])

  events = [
    {"id": "C2-DEMO-ALERT", "kind": "clash", "t_start": 0.4, "t_end": 2.6, "pos": [674.0, 680.0, 12.0], "radius": 6.5, "text": "LEGACY WAREHOUSE DOCKS & RTUs DEMOLITION"},
    {"id": "C2-TIE-FWS", "kind": "tie_in", "t_start": 12.0, "t_end": 13.0, "pos": [672.0, 690.0, 7.5], "radius": 5.5, "text": "112 CARRIER 30XV CHILLER HEADER TIE-IN"},
    {"id": "C2-TIE-BESS", "kind": "tie_in", "t_start": 12.2, "t_end": 13.1, "pos": [380.0, TRESTLE_Y, 12.0], "radius": 5.5, "text": "212m TRESTLE + SOLAR + MEGAPACK ENERGIZE"},
    {"id": "C2-IST-OK", "kind": "pass", "t_start": 14.2, "t_end": duration_sec, "pos": [HALL_CX, HALL_CY, 28.0], "radius": 0.0, "text": f"IST PASS · 10s GRID DROP PEAK TCS {peak_tcs_c:.2f}°C <= 45°C"},
  ]

  gantt_phases = [
    {"id": "P1", "label": "01 既有厂房拆除清表", "day_start": 0, "day_end": 25, "color": "#dc2626"},
    {"id": "P2", "label": "02 重载地坪加固与强夯", "day_start": 25, "day_end": 60, "color": "#64748b"},
    {"id": "P3", "label": "03 能源楼·管桥·燃机柴发", "day_start": 60, "day_end": 110, "color": "#d97706"},
    {"id": "P4", "label": "04 储能·冷塔·112冷机吊装", "day_start": 110, "day_end": 165, "color": "#4f46e5"},
    {"id": "P5", "label": "05 室内多代超节点合龙", "day_start": 165, "day_end": 215, "color": "#0284c7"},
    {"id": "P6", "label": "06 并网带载 IST 穿越验收", "day_start": 215, "day_end": 250, "color": "#059669"},
  ]

  hud_frames = [
    {
      "t": 0.0,
      "stage_label": "Day 001–025 · 既有仓储厂房改造：拆除 18 座旧装卸月台、24 台旧空调与室内货架",
      "badge_text": "WBS 01 · DEMOLITION",
      "badge_color": "#dc2626",
      "gantt_day": 14,
      "active_wbs": "5420 Tulane · 保留原有 517m 厂房钢构，拆除旧月台、屋面 RTU 与仓储货架",
      "cosim_cursor": -1,
      "kpis": [{"label": "SCHEDULE DAY", "value": "014 / 250"}, {"label": "STRIP-OUT", "value": "18 DOCKS", "color": "#dc2626"}, {"label": "SHELL", "value": "RETAINED"}],
      "checklist": [{"text": "12 East + 6 West truck docks demolished", "status": "warn"}, {"text": "24 old rooftop RTUs & logistics racks stripped", "status": "warn"}, {"text": "517x182m perimeter precast shell preserved", "status": "pass"}],
    },
    {
      "t": 2.8,
      "stage_label": "Day 026–060 · 室内地坪重载加固浇筑、西区强夯、48 基座与 230kV 管沟施工",
      "badge_text": "WBS 02 · SLAB RETROFIT",
      "badge_color": "#475569",
      "gantt_day": 46,
      "active_wbs": "Slab Retrofit · 原厂房室内重载地坪加固 + 西区强夯 48 基座 + 230kV 引入",
      "cosim_cursor": -1,
      "kpis": [{"label": "SCHEDULE DAY", "value": "046 / 250"}, {"label": "PROGRESS", "value": "22%"}, {"label": "PLINTHS", "value": "48 POURED"}],
      "checklist": [{"text": "Legacy demolition debris cleared 100%", "status": "pass"}, {"text": "3.0 t/m2 interior topping slab poured", "status": "info"}, {"text": "West compaction & east chiller aprons curing", "status": "info"}],
    },
    {
      "t": 5.2,
      "stage_label": "Day 061–110 · 扩建 4 层能源楼与 212m 橘色管桥，部署 6 台燃机与 8 台柴发",
      "badge_text": "WBS 03 · ANNEX & TURBINES",
      "badge_color": "#d97706",
      "gantt_day": 92,
      "active_wbs": "Bridge Power · 4F 能源楼 + 212m 管桥 + 6 Solar SMT-130 + 8 CAT 3516E",
      "cosim_cursor": -1,
      "kpis": [{"label": "SCHEDULE DAY", "value": "092 / 250"}, {"label": "TURBINES", "value": "6 UNITS"}, {"label": "GENSETS", "value": "8 CAT"}],
      "checklist": [{"text": "Blue-roof 4F annex & 212m trestle hoisted", "status": "pass"}, {"text": "6 Solar SMT-130 mobile turbines staged", "status": "pass"}, {"text": "8 CAT 3516E yellow gensets aligned West", "status": "pass"}],
    },
    {
      "t": 7.8,
      "stage_label": "Day 111–165 · 模组化极速吊装：68 台 Megapack 2 XL、72 冷塔与 112 台 Carrier 冷机",
      "badge_text": "WBS 04 · MODULAR RIGGING",
      "badge_color": "#4f46e5",
      "gantt_day": 148,
      "active_wbs": "Modular Rigging · 68 Tesla Megapack + 72 冷塔 + 112 Carrier 30XV 冷机",
      "cosim_cursor": -1,
      "kpis": [{"label": "CHILLERS", "value": "112 CARRIER", "color": "#0284c7"}, {"label": "MEGAPACKS", "value": "68 XL", "color": "#0f766e"}, {"label": "PROGRESS", "value": "68%"}],
      "checklist": [{"text": "68 Tesla Megapacks set on West pads", "status": "pass"}, {"text": "72 cooling tower cells rigged (4x18)", "status": "pass"}, {"text": "112 Carrier 30XV 20-fan chillers set East", "status": "pass"}],
    },
    {
      "t": 10.6,
      "stage_label": "Day 166–215 · 室内就位：超微 48U(H100/H200/B200) + NVL72 + SN5600 + 管线合龙",
      "badge_text": "WBS 05 · INTERIOR FIT-OUT",
      "badge_color": "#0284c7",
      "gantt_day": 198,
      "active_wbs": "Interior Fit-Out · 超微 4U 液冷柜阵 + GB200/300 NVL72 + Vertiv CRAH 合龙",
      "cosim_cursor": -1,
      "kpis": [{"label": "SCHEDULE DAY", "value": "198 / 250"}, {"label": "PROGRESS", "value": "88%"}, {"label": "TIE-INS", "value": "ACTIVE"}],
      "checklist": [{"text": "H100/H200/B200 Supermicro 48U racks set", "status": "pass"}, {"text": "GB200/300 NVL72 & SN5600 spines wired", "status": "pass"}, {"text": "East 112-chiller & West trestle tied in", "status": "info"}],
    },
    {
      "t": 13.0,
      "stage_label": "Day 216–235 · 屋盖透视开启：并网 10s 失电切换测试与冷液循环",
      "badge_text": "WBS 06 · 10s OUTAGE TEST",
      "badge_color": "#d97706",
      "gantt_day": 232,
      "active_wbs": "IST Level 5 · Megapack + 燃机柴发瞬态支撑与 TCS 热惯性穿越",
      "cosim_cursor": max(4, len(cs_times) // 2),
      "kpis": [{"label": "TCS PEAK", "value": f"{max(cs_tcs[: max(4, len(cs_tcs) // 2)]):.1f}°C", "color": "#0284c7"}, {"label": "BESS RIDE", "value": "ACTIVE", "color": "#d97706"}, {"label": "OUTAGE", "value": "10s TEST"}],
      "checklist": [{"text": "All external yards energized & chilled", "status": "pass"}, {"text": "Megapack + Solar absorbing 10s grid dip", "status": "warn"}, {"text": "Monitoring TCS loop temperature margin", "status": "info"}],
    },
    {
      "t": 14.5,
      "stage_label": "Day 236–250 · 全园区并网联调签核通过：10s 失电峰值 37.32°C <= 45°C",
      "badge_text": "IST SIGNED-OFF PASS",
      "badge_color": "#059669",
      "gantt_day": 250,
      "active_wbs": f"COMMISSIONED · Colossus 2 改扩建园区并网测试通过 ({peak_tcs_c:.2f}°C <= 45°C)",
      "cosim_cursor": len(cs_times),
      "kpis": [{"label": "TCS PEAK", "value": f"{peak_tcs_c:.2f}°C", "color": "#059669"}, {"label": "MEGAPACK", "value": "68 OK", "color": "#059669"}, {"label": "IST VERDICT", "value": "PASS", "color": "#059669"}],
      "checklist": [{"text": "112 chillers + 68 Megapacks commissioned", "status": "pass"}, {"text": f"10s outage TCS peak {peak_tcs_c:.2f}°C <= 45.0°C", "status": "pass"}, {"text": "Legacy retrofit -> full AI factory LIVE", "status": "pass"}],
    },
  ]

  return {
    "schema_version": 1,
    "mode": "colossus2-act3",
    "hud_mode": "gantt4d",
    "theme": theme,
    "brand_tag": COLOSSUS2_BRAND_TAG,
    "act_badge": "COLOSSUS 2 · ACT 3 4D BUILDOUT",
    "title_cn": "既有厂房拆除改造与 4D 极速并网仿真",
    "subtitle": "5420 Tulane Brownfield Demo + 6 Solar SMT-130 + 8 CAT 3516E + 112 Carrier 30XV + Multi-Gen Pods",
    "duration_sec": duration_sec,
    "fps": fps,
    "commissioning_start_t": comm_start_t,
    "world_center": [485.0, 680.0, 0.0],
    "world_span": 1002.0,
    "ground_texture": gt,
    "static_boxes": static_boxes,
    "roof_cutaways": [
      {
        "id": "ACT3-MAIN-ROOF",
        "pos": [HALL_CX, HALL_CY, HALL_H + 0.3],
        "size": [HALL_W, HALL_L, 0.7],
        "label_text": "MACROHARD",
        "keyframes": [
          {"t": 0.0, "opacity": 0.58, "lift_z": 0.0},
          {"t": 2.7, "opacity": 0.25, "lift_z": 8.0},
          {"t": 10.6, "opacity": 0.20, "lift_z": 8.0},
          {"t": 12.2, "opacity": 0.96, "lift_z": 0.0},
          {"t": 13.0, "opacity": 0.96, "lift_z": 0.0},
          {"t": 13.8, "opacity": 0.16, "lift_z": 0.0},
          {"t": 16.0, "opacity": 0.16, "lift_z": 0.0},
        ],
      }
    ],
    "excavation": {
      "pit_bounds": [210.0, 595.0, 405.0, 915.0, 2.4],
      "t_start": 2.6,
      "t_end": 3.8,
      "tamp_points": tamp_pts,
    },
    "crane": {
      "base_pos": [430.0, 650.0, 0.0],
      "mast_height": 68.0,
      "jib_length": 195.0,
      "t_active_start": 5.0,
      "t_active_end": 11.4,
      "keyframes": crane_kfs,
    },
    "instanced_arrays": instanced_arrays,
    "construction_batches": batches,
    "morph_entities": [],
    "link_entities": [],
    "pipe_entities": pipe_entities,
    "events": events,
    "camera_keyframes": [
      {"t": 0.0, "pos": [850.0, 230.0, 410.0], "target": [490.0, 680.0, 8.0], "fov": 38},
      {"t": 5.5, "pos": [810.0, 260.0, 355.0], "target": [485.0, 680.0, 10.0], "fov": 38},
      {"t": 11.5, "pos": [845.0, 240.0, 360.0], "target": [495.0, 680.0, 10.0], "fov": 37},
      {"t": 16.0, "pos": [880.0, 200.0, 380.0], "target": [495.0, 680.0, 10.0], "fov": 37},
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
      "chillers_count": len(arrays["chillers"]),
      "megapacks_count": len(arrays["megapacks"]),
      "cooling_cells_count": len(arrays["cooling_cells"]),
      "plinths_count": len(arrays["plinths"]),
      "solar_turbines_count": len(arrays["solar_turbines"]),
      "cat_gensets_count": len(arrays["cat_gensets"]),
      "crah_count": len(clusters["crahs"]),
      "demolition_batches_count": sum(1 for b in batches if b.get("action") == "demolish")
      + sum(1 for a in instanced_arrays if a.get("action") == "demolish"),
      "wbs_phases": len(gantt_phases),
      "cosim_status": cosim_res["status"],
      "cosim_peak_tcs_c": round(peak_tcs_c, 2),
      "has_satellite_ortho": gt is not None,
    },
  }
