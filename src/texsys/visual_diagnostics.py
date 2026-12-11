"""Headless 3D diagnostic visualization, SVG vector rendering, WebGL PNG capture, and MP4 replay compiler."""

from __future__ import annotations

from html import escape
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from texsys.execution import build_project
from texsys.formal import _load_json
from texsys.judge_engine import run_judge
from texsys.project import ProjectError, inspect_project

REPO_ROOT = Path(__file__).resolve().parents[2]
HEADLESS_RENDER_SCRIPT = REPO_ROOT / "tools" / "render_scene_headless.mjs"

VALID_VIEWS = ("hero", "iso", "corridor", "top", "front", "closeup", "composite")
VALID_THEMES = ("light", "dark")
VALID_FORMATS = ("png", "svg")
VALID_STYLES = ("diagnostic", "showcase")


def _find_js_runtime() -> str | None:
  override = os.environ.get("TEXSYS_JS_RUNTIME", "").strip()
  if override:
    return shutil.which(override) or (override if Path(override).is_file() else None)
  return shutil.which("bun") or shutil.which("node")

_LAYER_SPECS: tuple[dict[str, Any], ...] = (
  {"order": 0, "id": "site_arch", "label": "Site & Architecture Shell", "color": "#cbd5e1", "ghost": True, "opacity": 0.14},
  {"order": 1, "id": "structure", "label": "Structure & Foundations", "color": "#94a3b8", "ghost": True, "opacity": 0.22},
  {"order": 2, "id": "equipment", "label": "IT Pods, Racks & Plant", "color": "#334155", "ghost": False, "opacity": 0.94},
  {"order": 3, "id": "cooling_liquid", "label": "Liquid Cooling & Water (TCS/FWS/CW)", "color": "#0284c7", "ghost": False, "opacity": 0.96},
  {"order": 4, "id": "hvac_air", "label": "Air & Ventilation", "color": "#10b981", "ghost": False, "opacity": 0.95},
  {"order": 5, "id": "power_electrical", "label": "Power, Busways & Earthing", "color": "#d97706", "ghost": False, "opacity": 0.96},
  {"order": 6, "id": "fire_telecom_fuel", "label": "Fire, Fuel & Telecom", "color": "#dc2626", "ghost": False, "opacity": 0.96},
)


def classify_usd_prim(
  prim_path: str,
  facets: dict[str, Any] | None = None,
  name: str = "",
) -> dict[str, Any]:
  """Classify an OpenUSD prim into one of 7 architectural/MEP visualization layers."""
  p = f"{prim_path} {name}".lower()
  f = facets or {}
  disc = str(f.get("discipline") or "").lower()
  role = str(f.get("role") or "").lower()

  def _spec(order: int, *, color: str | None = None, ghost: bool | None = None, opacity: float | None = None, category: str = "") -> dict[str, Any]:
    base = dict(_LAYER_SPECS[order])
    return {
      "layer_order": order,
      "layer_id": base["id"],
      "layer_label": base["label"],
      "hex_color": color or base["color"],
      "ghost": base["ghost"] if ghost is None else ghost,
      "opacity": base["opacity"] if opacity is None else opacity,
      "category": category or role or base["id"],
    }

  # 6. Fire, Fuel & Telecom (check before generic pipes/lighting)
  if any(k in p for k in ("/firesystems", "sprinkler", "fire_", "egress")) or disc == "fire":
    return _spec(6, color="#dc2626", category="fire")
  if any(k in p for k in ("/fuel", "fuel_", "daytank", "genset_fuel")):
    return _spec(6, color="#e11d48", category="fuel")
  if any(k in p for k in ("/telecom", "fiber", "oob", "switch_tray")) or disc == "telecom":
    return _spec(6, color="#6366f1", category="telecom")

  # 5. Power, Busways, Lighting & Earthing
  if any(k in p for k in ("/powerroutes/a", "power_a", "busway_a")):
    return _spec(5, color="#ea580c", category="busway")
  if any(k in p for k in ("/powerroutes/b", "power_b", "busway_b")):
    return _spec(5, color="#f59e0b", category="busway")
  if any(k in p for k in ("/powerroutes", "/facilitypower", "/power", "busway", "ups", "transformer", "switchgear")) or disc == "electrical":
    if any(k in p for k in ("/earthing", "/lightning", "ground", "rebar_bond")):
      return _spec(5, color="#eab308", category="earthing")
    if any(k in p for k in ("/lightingdistribution", "/emergencylighting", "luminaire")):
      return _spec(5, color="#f59e0b", category="lighting")
    return _spec(5, color="#d97706", category="busway")
  if any(k in p for k in ("/earthing", "/lightning", "ground_rod", "mast")):
    return _spec(5, color="#eab308", category="earthing")
  if any(k in p for k in ("/lightingdistribution", "/emergencylighting")):
    return _spec(5, color="#f59e0b", category="lighting")

  # 3. Liquid Cooling & Facility Water
  if any(k in p for k in ("/tcs", "liquid", "manifold", "coldplate", "cdu")):
    return _spec(3, color="#0284c7", category="tcs_pipe")
  if any(k in p for k in ("/fws", "/cwnetwork", "/coolingwater", "/wetutilities", "/sitestorm", "chilled", "condenser", "pipe", "buffer")) or disc in {"plumbing", "hydraulic"}:
    return _spec(3, color="#1d6fd6", category="pipe")

  # 4. HVAC Air & Ventilation
  if any(k in p for k in ("/air", "airdistribution", "crac", "ahu", "duct", "plenum")) or disc in {"hvac", "mechanical"}:
    return _spec(4, color="#10b981", category="hvac_air")

  # 2. IT Pods, Racks & Plant Equipment
  if any(k in p for k in ("/itpods", "/pods", "/generatoryard", "/coolingplant", "rack", "switch", "genset", "chiller", "tower")) or disc == "it":
    is_shell = any(k in p for k in ("enclosure", "housing", "shell", "envelope", "canopy", "roof", "wall"))
    if is_shell:
      return _spec(0, color="#cbd5e1", ghost=True, opacity=0.14, category="pod_shell")
    if "cooling" in p or "tower" in p or "chiller" in p:
      return _spec(2, color="#0f766e", ghost=False, opacity=0.92, category="plant")
    if "generator" in p or "genset" in p:
      return _spec(2, color="#475569", ghost=False, opacity=0.92, category="genset")
    return _spec(2, color="#1e3a5f", ghost=False, opacity=0.92, category="rack")

  # 1. Structure & Foundations
  if any(k in p for k in ("/structure", "/frame", "/bracedframe", "/lateral", "/rooftransfer", "/equipmentfoundations", "column", "beam", "footing", "foundation", "slab", "deck")) or disc == "structure" or role in {"column", "beam", "slab", "footing"}:
    return _spec(1, color="#94a3b8", ghost=True, opacity=0.22, category="structure")

  # 0. Site & Architecture Shell (default background envelope)
  if any(k in p for k in ("/site", "/formation", "/architecture", "/exitaccess", "/roof", "wall", "floor", "ramp", "door")) or disc == "architecture" or role in {"wall", "floor", "roof", "ceiling", "shell"}:
    return _spec(0, color="#cbd5e1", ghost=True, opacity=0.13, category="architecture")

  return _spec(2, color="#475569", ghost=False, opacity=0.88, category="equipment")

_THEME_PALETTES: dict[str, dict[str, str]] = {
  "light": {
    "bg": "#f4f7fa",
    "canvas_bg": "#edf2f7",
    "grid": "#cbd5e1",
    "shell_stroke": "#94a3b8",
    "shell_fill": "#e2e8f0",
    "column": "#64748b",
    "rack": "#1e3a5f",
    "cdu": "#0d9488",
    "chiller": "#2563eb",
    "ups": "#4f46e5",
    "pipe": "#1d6fd6",
    "busway": "#d97706",
    "cable": "#0284c7",
    "tray": "#3b82f6",
    "envelope": "#06b6d4",
    "door_ok": "#0891b2",
    "violation": "#dc2626",
    "warning": "#d97706",
    "pass": "#059669",
    "hud_bg": "#ffffff",
    "hud_border": "#cbd5e1",
    "text_primary": "#0f172a",
    "text_secondary": "#475569",
    "text_muted": "#64748b",
    "bar_track": "#e2e8f0",
  },
  "dark": {
    "bg": "#0b111a",
    "canvas_bg": "#0f172a",
    "grid": "#1e293b",
    "shell_stroke": "#475569",
    "shell_fill": "#1e293b",
    "column": "#64748b",
    "rack": "#38bdf8",
    "cdu": "#10b981",
    "chiller": "#60a5fa",
    "ups": "#818cf8",
    "pipe": "#3b82f6",
    "busway": "#f59e0b",
    "cable": "#22d3ee",
    "tray": "#60a5fa",
    "envelope": "#06b6d4",
    "door_ok": "#22d3ee",
    "violation": "#f43f5e",
    "warning": "#fbbf24",
    "pass": "#34d399",
    "hud_bg": "#111827",
    "hud_border": "#334155",
    "text_primary": "#f8fafc",
    "text_secondary": "#cbd5e1",
    "text_muted": "#94a3b8",
    "bar_track": "#1e293b",
  },
}

_DIMENSION_LABELS: dict[str, str] = {
  "annual_energy_water": "8760h Energy/Water",
  "ai_goodput": "AI Goodput",
  "reliability_blast_radius": "Blast Radius",
  "robustness_upgradeability": "Upgradeability",
  "constructability_schedule": "Schedule NPV",
}


def _vec3(values: Any, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> list[float]:
  if isinstance(values, (list, tuple)) and len(values) >= 3:
    return [float(values[0]), float(values[1]), float(values[2])]
  return [default[0], default[1], default[2]]


def _box_entry(
  obj_id: str,
  name: str,
  category: str,
  discipline: str,
  origin: list[float],
  size: list[float],
  *,
  ghost: bool = False,
  status: str = "ok",
  meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
  return {
    "id": obj_id,
    "name": name,
    "kind": "box",
    "category": category,
    "discipline": discipline,
    "origin_m": [round(origin[0], 4), round(origin[1], 4), round(origin[2], 4)],
    "size_m": [round(max(size[0], 0.05), 4), round(max(size[1], 0.05), 4), round(max(size[2], 0.05), 4)],
    "ghost": ghost,
    "status": status,
    "meta": meta or {},
  }


def _pipe_entry(
  seg_id: str,
  name: str,
  category: str,
  discipline: str,
  p0: list[float],
  p1: list[float],
  radius_m: float,
  *,
  status: str = "ok",
  meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
  return {
    "id": seg_id,
    "name": name,
    "kind": "cylinder",
    "category": category,
    "discipline": discipline,
    "p0_m": [round(p0[0], 4), round(p0[1], 4), round(p0[2], 4)],
    "p1_m": [round(p1[0], 4), round(p1[1], 4), round(p1[2], 4)],
    "radius_m": round(max(radius_m, 0.025), 4),
    "ghost": False,
    "status": status,
    "meta": meta or {},
  }


def _polygon_entry(
  poly_id: str,
  name: str,
  category: str,
  discipline: str,
  points_2d: list[list[float]],
  *,
  z_m: float = 0.04,
  height_m: float = 0.06,
  status: str = "ok",
) -> dict[str, Any]:
  return {
    "id": poly_id,
    "name": name,
    "kind": "prism",
    "category": category,
    "discipline": discipline,
    "points_2d": [[round(float(pt[0]), 4), round(float(pt[1]), 4)] for pt in points_2d],
    "z_m": z_m,
    "height_m": height_m,
    "ghost": True,
    "status": status,
    "meta": {},
  }


def _collect_violation_targets(violations: list[dict[str, Any]]) -> tuple[set[str], list[tuple[str, str, str]]]:
  """Extract directly referenced IDs and clash pairs from diagnostic violation payloads."""
  hit_ids: set[str] = set()
  clash_pairs: list[tuple[str, str, str]] = []
  for v in violations:
    target = str(v.get("target") or "")
    rule = str(v.get("rule") or "")
    msg = str(v.get("message") or "")
    if "<->" in target:
      left, right = [part.strip() for part in target.split("<->", 1)]
      hit_ids.update((left, right))
      clash_pairs.append((left, right, f"{rule}: {msg}"))
    elif target:
      hit_ids.add(target)
      if "." in target:
        hit_ids.add(target.split(".", 1)[-1])
    for token in msg.replace(":", " ").replace(",", " ").split():
      if "-" in token and len(token) <= 32:
        hit_ids.add(token.strip("()."))
  return hit_ids, clash_pairs


def _compute_bounds(
  objects: list[dict[str, Any]],
) -> tuple[list[float], list[float]]:
  min_pt = [float("inf"), float("inf"), float("inf")]
  max_pt = [float("-inf"), float("-inf"), float("-inf")]

  def _expand(x: float, y: float, z: float) -> None:
    min_pt[0] = min(min_pt[0], x)
    min_pt[1] = min(min_pt[1], y)
    min_pt[2] = min(min_pt[2], z)
    max_pt[0] = max(max_pt[0], x)
    max_pt[1] = max(max_pt[1], y)
    max_pt[2] = max(max_pt[2], z)

  for obj in objects:
    kind = obj.get("kind")
    if kind == "box":
      ox, oy, oz = obj["origin_m"]
      sx, sy, sz = obj["size_m"]
      _expand(ox, oy, oz)
      _expand(ox + sx, oy + sy, oz + sz)
    elif kind == "cylinder":
      r = float(obj.get("radius_m", 0.05))
      for p in (obj["p0_m"], obj["p1_m"]):
        _expand(p[0] - r, p[1] - r, p[2] - r)
        _expand(p[0] + r, p[1] + r, p[2] + r)
    elif kind == "prism":
      z = float(obj.get("z_m", 0.0))
      h = float(obj.get("height_m", 0.05))
      for x, y in obj.get("points_2d") or []:
        _expand(x, y, z)
        _expand(x, y, z + h)
    elif kind == "polyline":
      r = float(obj.get("radius_m", 0.04))
      for p in obj.get("points_m") or []:
        _expand(p[0] - r, p[1] - r, p[2] - r)
        _expand(p[0] + r, p[1] + r, p[2] + r)
    elif kind == "mesh":
      for p in obj.get("points") or []:
        _expand(float(p[0]), float(p[1]), float(p[2]))

  if not math.isfinite(min_pt[0]):
    return [0.0, 0.0, 0.0], [10.0, 8.0, 4.0]
  return [round(v, 4) for v in min_pt], [round(v, 4) for v in max_pt]


def _center_of_object(obj: dict[str, Any]) -> list[float] | None:
  kind = obj.get("kind")
  if kind == "box":
    ox, oy, oz = obj["origin_m"]
    sx, sy, sz = obj["size_m"]
    return [ox + sx * 0.5, oy + sy * 0.5, oz + sz * 0.5]
  if kind == "cylinder":
    p0, p1 = obj["p0_m"], obj["p1_m"]
    return [(p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5, (p0[2] + p1[2]) * 0.5]
  if kind == "prism":
    pts = obj.get("points_2d") or []
    if not pts:
      return None
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    return [cx, cy, float(obj.get("z_m", 0.0)) + float(obj.get("height_m", 0.05)) * 0.5]
  if kind == "polyline":
    pts = obj.get("points_m") or []
    if not pts:
      return None
    return [
      sum(p[0] for p in pts) / len(pts),
      sum(p[1] for p in pts) / len(pts),
      sum(p[2] for p in pts) / len(pts),
    ]
  if kind == "mesh":
    pts = obj.get("points") or []
    if not pts:
      return None
    return [
      sum(float(p[0]) for p in pts) / len(pts),
      sum(float(p[1]) for p in pts) / len(pts),
      sum(float(p[2]) for p in pts) / len(pts),
    ]
  return None


def _build_derived_design_scene(
  root: Path,
  *,
  judge_mode: str = "full",
  fresh: bool = False,
) -> dict[str, Any]:
  if fresh:
    cache_dir = root / "build" / "judge-cache"
    if cache_dir.is_dir():
      shutil.rmtree(cache_dir)

  report = run_judge(root, mode=judge_mode, write_outputs=False)
  design_path = root / "src" / "derived-design.json"
  doc = _load_json(design_path.read_text(encoding="utf-8"))

  violations = list(report.get("violations") or [])
  unresolved = list(report.get("unresolved") or [])
  hit_ids, clash_pairs = _collect_violation_targets(violations)
  has_hyd_violation = any(str(v.get("domain", "")).upper() == "FRC" for v in violations)
  has_eeo_violation = any(str(v.get("domain", "")).upper() == "EEO" for v in violations)
  has_trc_violation = any(str(v.get("domain", "")).upper() == "TRC" for v in violations)

  objects: list[dict[str, Any]] = []
  by_id: dict[str, dict[str, Any]] = {}

  for obs in doc.get("obstacles") or []:
    oid = str(obs.get("id") or "OBS")
    status = "violation" if oid in hit_ids else "ok"
    entry = _box_entry(
      oid,
      oid,
      str(obs.get("kind") or "column"),
      "structure",
      _vec3(obs.get("origin_m")),
      _vec3(obs.get("size_m"), (0.5, 0.5, 4.0)),
      ghost=True,
      status=status,
    )
    objects.append(entry)
    by_id[oid] = entry

  rack_boxes: list[dict[str, Any]] = []
  for idx, plc in enumerate(doc.get("placements") or []):
    pid = str(plc.get("id") or f"PLC-{idx + 1}")
    cat = str(plc.get("category") or "equipment").lower()
    disc = "hvac" if cat in {"cdu", "chiller", "cooling_tower", "pump"} else "electrical" if cat == "ups" else "equipment"
    is_hit = pid in hit_ids or (cat == "rack" and (has_trc_violation or has_eeo_violation))
    status = "violation" if pid in hit_ids else ("warning" if is_hit else "ok")
    entry = _box_entry(
      pid,
      pid,
      cat,
      disc,
      _vec3(plc.get("origin_m")),
      _vec3(plc.get("size_m"), (0.6, 1.2, 2.2)),
      ghost=False,
      status=status,
    )
    objects.append(entry)
    by_id[pid] = entry
    if cat == "rack":
      rack_boxes.append(entry)

    swing = plc.get("door_swing_polygon")
    if isinstance(swing, list) and len(swing) >= 3:
      swing_id = f"{pid}-DOOR-SWING"
      swing_status = "violation" if pid in hit_ids else "ok"
      poly = _polygon_entry(swing_id, f"{pid} Door Sweep", "door_swing", "architecture", swing, status=swing_status)
      objects.append(poly)
      by_id[swing_id] = poly

  for idx, seg in enumerate(doc.get("pipe_segments_3d") or []):
    sid = str(seg.get("id") or f"PIPE-{idx + 1}")
    status = "violation" if (sid in hit_ids or has_hyd_violation) else "ok"
    entry = _pipe_entry(
      sid,
      sid,
      "pipe",
      "hvac",
      _vec3(seg.get("p0_m")),
      _vec3(seg.get("p1_m"), (4.0, 0.0, 3.0)),
      float(seg.get("outer_radius_m", 0.08)),
      status=status,
    )
    objects.append(entry)
    by_id[sid] = entry

  # Synthesize overhead electrical busway bar above rack placements when electrical_network exists
  elec = doc.get("electrical_network") or {}
  if isinstance(elec.get("branches"), list) and elec["branches"]:
    if rack_boxes:
      min_rx = min(b["origin_m"][0] for b in rack_boxes)
      max_rx = max(b["origin_m"][0] + b["size_m"][0] for b in rack_boxes)
      avg_ry = sum(b["origin_m"][1] + b["size_m"][1] * 0.5 for b in rack_boxes) / len(rack_boxes)
      bus_z = max(b["origin_m"][2] + b["size_m"][2] for b in rack_boxes) + 0.45
    else:
      min_rx, max_rx, avg_ry, bus_z = 2.0, 12.0, 2.0, 2.85
    if abs(max_rx - min_rx) < 1.5:
      max_rx = min_rx + 6.0
    bus_status = "violation" if has_eeo_violation else "ok"
    bus_id = str(elec["branches"][0].get("id") or "BUSWAY-MAIN")
    bus_entry = _box_entry(
      bus_id,
      f"Busway ({bus_id})",
      "busway",
      "electrical",
      [min_rx, avg_ry - 0.14, bus_z],
      [max_rx - min_rx, 0.28, 0.18],
      ghost=False,
      status=bus_status,
    )
    objects.append(bus_entry)
    by_id[bus_id] = bus_entry

  # Build architectural bounding shell + callout markers
  bounds_min, bounds_max = _compute_bounds(objects)
  pad = 1.6
  shell_origin = [bounds_min[0] - pad, bounds_min[1] - pad, 0.0]
  shell_size = [
    max(6.0, (bounds_max[0] - bounds_min[0]) + pad * 2.0),
    max(5.0, (bounds_max[1] - bounds_min[1]) + pad * 2.0),
    max(4.5, bounds_max[2] + 0.8),
  ]

  markers: list[dict[str, Any]] = []
  for left_id, right_id, label in clash_pairs:
    c_left = _center_of_object(by_id[left_id]) if left_id in by_id else None
    c_right = _center_of_object(by_id[right_id]) if right_id in by_id else None
    if c_left and c_right:
      mid = [(c_left[i] + c_right[i]) * 0.5 for i in range(3)]
      markers.append({
        "kind": "clash_pair",
        "from": c_left,
        "to": c_right,
        "at": mid,
        "label": f"{left_id} <-> {right_id}",
        "detail": label,
        "severity": "error",
      })
  for v in violations[:8]:
    target = str(v.get("target") or "")
    if "<->" in target:
      continue
    matched_obj = by_id.get(target)
    if matched_obj is None and has_hyd_violation:
      matched_obj = next((o for o in objects if o["category"] == "pipe"), None)
    if matched_obj is None and has_eeo_violation:
      matched_obj = next((o for o in objects if o["category"] == "busway"), None)
    if matched_obj is None and rack_boxes:
      matched_obj = rack_boxes[0]
    pt = _center_of_object(matched_obj) if matched_obj else [(bounds_min[0] + bounds_max[0]) * 0.5, (bounds_min[1] + bounds_max[1]) * 0.5, 2.0]
    markers.append({
      "kind": "violation_pin",
      "at": pt,
      "label": str(v.get("rule") or "VIOLATION"),
      "detail": str(v.get("message") or ""),
      "severity": "error",
    })

  racks = doc.get("racks") or []
  total_it_kw = sum(float(r.get("power_kw", 0.0)) for r in racks if isinstance(r, dict))
  unsat = report.get("unsat_core") or {}
  hard_clashes = sum(1 for v in violations if "CLASH" in str(v.get("rule", "")).upper())

  return {
    "schema_version": 1,
    "source_kind": "derived-design",
    "project_name": str(report.get("project_name") or doc.get("project_name") or root.name),
    "mode": str(report.get("mode") or judge_mode),
    "verdict": str(report.get("verdict") or ("pass" if not violations and not unresolved else "fail")).upper(),
    "hard_gate": bool(report.get("hard_gate", False)),
    "score_100": round(float(report.get("score_100", 0.0)), 2),
    "diagnostic_score_100": round(float(report.get("diagnostic_score_100", 0.0)), 2),
    "kpis": {
      "objects": len(objects),
      "racks": len(racks),
      "it_kw": round(total_it_kw, 1),
      "hard_clashes": hard_clashes,
      "violations": len(violations),
      "unresolved": len(unresolved),
    },
    "violations": violations,
    "unresolved": unresolved,
    "top_bottlenecks": list(report.get("top_bottlenecks") or [])[:6],
    "dimensions": dict(report.get("dimensions") or {}),
    "weights": dict(report.get("weights") or {}),
    "unsat_core": unsat,
    "shell": {"origin_m": shell_origin, "size_m": shell_size},
    "bounds_min": bounds_min,
    "bounds_max": bounds_max,
    "objects": objects,
    "markers": markers,
  }


def _build_6domain_study_scene(root: Path) -> dict[str, Any]:
  """Build 3D diagnostic scene for 6-domain Sign-Off workspaces (e.g., t07 / aidc-6domain-signoff)."""
  build_res = build_project(root)
  build_report = json.loads(Path(build_res.report).read_text(encoding="utf-8"))
  target_entries = list(build_report.get("targets") or [])

  all_violations: list[dict[str, Any]] = []
  all_unresolved: list[dict[str, Any]] = []
  domain_statuses: dict[str, str] = {}
  for entry in target_entries:
    st = str(entry.get("status") or "indeterminate")
    for diag in entry.get("diagnostics") or []:
      dom = str(diag.get("domain") or diag.get("rule") or "CHECK").upper()
      domain_statuses[dom] = st
      for v in diag.get("violations") or []:
        all_violations.append(dict(v))
      for u in diag.get("unresolved") or []:
        all_unresolved.append(dict(u))
      if st == "fail" and not diag.get("violations"):
        all_violations.append({"rule": diag.get("rule", "CHECK-FAIL"), "domain": dom, "target": dom, "message": diag.get("message", "")})
      if st == "indeterminate" and not diag.get("unresolved"):
        all_unresolved.append({"reason": diag.get("rule", "INDETERMINATE"), "target": dom, "message": diag.get("message", "")})

  grc = _load_json((root / "src" / "grc-study.json").read_text(encoding="utf-8"))
  frc_path = root / "src" / "frc-study.json"
  frc = _load_json(frc_path.read_text(encoding="utf-8")) if frc_path.is_file() else {}

  hit_ids, _ = _collect_violation_targets(all_violations)
  objects: list[dict[str, Any]] = []
  markers: list[dict[str, Any]] = []

  for obs in grc.get("obstacles") or []:
    lo = _vec3(obs.get("min_m"))
    hi = _vec3(obs.get("max_m"), (1.0, 1.0, 4.0))
    oid = str(obs.get("id") or "OBS")
    objects.append(_box_entry(
      oid, oid, "column", "structure",
      lo, [hi[i] - lo[i] for i in range(3)],
      ghost=True, status="violation" if oid in hit_ids else "ok",
    ))

  for env in grc.get("service_envelopes") or []:
    lo = _vec3(env.get("min_m"))
    hi = _vec3(env.get("max_m"), (2.0, 2.0, 2.2))
    eid = str(env.get("id") or "ENV")
    objects.append(_box_entry(
      eid, eid, "service_envelope", "architecture",
      lo, [hi[i] - lo[i] for i in range(3)],
      ghost=True, status="violation" if eid in hit_ids else "ok",
    ))

  for idx, route in enumerate(grc.get("cable_routes") or []):
    rid = str(route.get("id") or f"CABLE-{idx + 1}")
    pts = [_vec3(p) for p in (route.get("waypoints_m") or [])]
    if len(pts) >= 2:
      objects.append({
        "id": rid,
        "name": rid,
        "kind": "polyline",
        "category": "cable",
        "discipline": "electrical",
        "points_m": [[p[0], p[1], p[2] + 0.35] for p in pts],
        "radius_m": 0.06,
        "ghost": False,
        "status": "violation" if rid in hit_ids else "ok",
        "meta": {},
      })

  # Render manifold rack branches as 3D physical manifold rack array
  manifolds = frc.get("branch_manifolds") or []
  for m_idx, mf in enumerate(manifolds):
    mid = str(mf.get("id") or f"MANIFOLD-{m_idx + 1}")
    total_b = max(1, int(mf.get("total_branches", 18)))
    isolated_b = max(0, int(mf.get("isolated_branches", 0)))
    is_bad = mid in hit_ids or isolated_b > 0
    base_x = 0.6 + m_idx * 4.5
    base_y = 3.2
    objects.append(_box_entry(
      f"{mid}-HDR",
      f"{mid} Header",
      "cdu",
      "hvac",
      [base_x - 0.1, base_y, 2.25],
      [total_b * 0.22 + 0.2, 0.32, 0.22],
      ghost=False,
      status="violation" if is_bad else "ok",
    ))
    for b_idx in range(total_b):
      branch_isolated = b_idx >= (total_b - isolated_b)
      bx = base_x + b_idx * 0.22
      objects.append(_pipe_entry(
        f"{mid}-BR-{b_idx + 1:02d}",
        f"{mid} Br {b_idx + 1}",
        "pipe",
        "hvac",
        [bx, base_y + 0.16, 0.2],
        [bx, base_y + 0.16, 2.25],
        0.045,
        status="violation" if branch_isolated else "ok",
      ))
    if is_bad:
      markers.append({
        "kind": "violation_pin",
        "at": [base_x + total_b * 0.11, base_y + 0.16, 2.45],
        "label": "FRC-COUPLER-BRANCH-001",
        "detail": f"{mid}: {total_b - isolated_b}/{total_b} branches active (isolated={isolated_b})",
        "severity": "error",
      })

  bounds_min, bounds_max = _compute_bounds(objects)
  pad = 1.2
  shell_origin = [bounds_min[0] - pad, bounds_min[1] - pad, 0.0]
  shell_size = [
    max(6.0, (bounds_max[0] - bounds_min[0]) + pad * 2.0),
    max(5.0, (bounds_max[1] - bounds_min[1]) + pad * 2.0),
    max(4.5, bounds_max[2] + 0.8),
  ]
  project = inspect_project(root)
  proj_name = project.name if project is not None else root.name
  passed_targets = sum(1 for t in target_entries if t.get("status") == "pass")
  heat_kw = sum(float(m.get("liquid_heat_kw", 0.0)) for m in manifolds)

  bottlenecks: list[dict[str, Any]] = []
  for idx, t in enumerate(target_entries):
    st = str(t.get("status") or "indeterminate")
    first_diag = next(iter(t.get("diagnostics") or [{}]), {})
    dom = str(first_diag.get("domain") or first_diag.get("kind") or f"TARGET-{idx + 1}").upper()
    rule_id = str(first_diag.get("rule") or t.get("id") or dom)
    cid = rule_id.split(":")[-1].upper()[:26]
    bottlenecks.append({
      "constraint_id": cid,
      "domain": dom,
      "observed": st.upper(),
      "limit": "PASS",
      "unit": "",
      "margin_pct": 100.0 if st == "pass" else (-20.0 if st == "fail" else 0.0),
      "status": "OK" if st == "pass" else ("FAIL" if st == "fail" else "INDET"),
    })
  bottlenecks.sort(key=lambda b: (0 if b["status"] == "FAIL" else (1 if b["status"] == "INDET" else 2)))

  return {
    "schema_version": 1,
    "source_kind": "6domain-signoff",
    "project_name": proj_name,
    "mode": "full-6domain",
    "verdict": "PASS" if build_res.status == "pass" else build_res.status.upper(),
    "hard_gate": build_res.status == "pass",
    "score_100": round((passed_targets / max(1, len(target_entries))) * 100.0, 2),
    "diagnostic_score_100": 100.0 if build_res.status == "pass" else 0.0,
    "kpis": {
      "objects": len(objects),
      "racks": len(manifolds),
      "it_kw": round(heat_kw, 1),
      "hard_clashes": 0,
      "violations": len(all_violations),
      "unresolved": len(all_unresolved),
      "targets_passed": f"{passed_targets}/{len(target_entries)}",
    },
    "violations": all_violations,
    "unresolved": all_unresolved,
    "top_bottlenecks": bottlenecks[:6],
    "dimensions": {},
    "weights": {},
    "unsat_core": {"conflict_count": len(all_violations)},
    "shell": {"origin_m": shell_origin, "size_m": shell_size},
    "bounds_min": bounds_min,
    "bounds_max": bounds_max,
    "objects": objects,
    "markers": markers,
  }


def _build_usd_scene(root: Path, scene_file: str) -> dict[str, Any]:
  from texsys.studio.scene import ScenePreview

  project = inspect_project(root)
  proj_name = project.name if project is not None else root.name
  build_dir = project.build if project is not None else "build"
  preview = ScenePreview(root, build_dir)
  payload = preview.read_file(scene_file, geometry_only=True)
  raw_objs = list(payload.get("objects") or [])
  cae = payload.get("cae_overlay") or {}
  diags_by_prim: dict[str, list[dict[str, Any]]] = dict(cae.get("diagnostics_by_prim") or {})

  objects: list[dict[str, Any]] = []
  mep_objects: list[dict[str, Any]] = []
  violations: list[dict[str, Any]] = []
  markers: list[dict[str, Any]] = []
  layer_counts: dict[int, int] = {spec["order"]: 0 for spec in _LAYER_SPECS}

  for raw in raw_objs:
    pts = list(raw.get("points") or [])
    faces = list(raw.get("faces") or [])
    if not pts or not faces:
      continue
    prim_path = str(raw.get("prim_path") or raw.get("id") or "")
    facets = raw.get("facets") or {}
    prim_name = str(raw.get("name") or prim_path)
    cls = classify_usd_prim(prim_path, facets, prim_name)
    disc = str(facets.get("discipline") or cls["layer_id"]).lower()
    prim_diags = diags_by_prim.get(prim_path) or []
    has_err = any(str(d.get("severity", "error")).lower() in {"error", "fail", "critical"} for d in prim_diags)
    has_warn = any(str(d.get("severity", "")).lower() == "warning" for d in prim_diags)
    status = "violation" if has_err else ("warning" if has_warn else "ok")
    layer_order = int(cls["layer_order"])
    layer_counts[layer_order] = layer_counts.get(layer_order, 0) + 1

    entry = {
      "id": str(raw.get("id") or prim_path),
      "name": prim_name,
      "kind": "mesh",
      "category": cls["category"],
      "discipline": disc,
      "layer_order": layer_order,
      "layer_id": cls["layer_id"],
      "layer_label": cls["layer_label"],
      "hex_color": cls["hex_color"],
      "opacity": 0.96 if status != "ok" else cls["opacity"],
      "points": pts,
      "faces": faces,
      "ghost": bool(cls["ghost"] and status == "ok"),
      "status": status,
      "color": raw.get("color"),
      "meta": {"prim_path": prim_path},
    }
    objects.append(entry)
    if layer_order >= 2 and "site" not in prim_path.lower():
      mep_objects.append(entry)

    for d in prim_diags:
      violations.append({
        "rule": str(d.get("rule_id") or "USD-DIAG"),
        "domain": disc.upper(),
        "target": prim_path,
        "message": str(d.get("message") or ""),
      })
      center = _center_of_object(entry)
      if center:
        markers.append({
          "kind": "violation_pin",
          "at": center,
          "label": str(d.get("rule_id") or prim_path),
          "detail": str(d.get("message") or ""),
          "severity": "error" if has_err else "warning",
        })

  bounds_min, bounds_max = _compute_bounds(objects)
  hall_min, hall_max = _compute_bounds(mep_objects) if mep_objects else (bounds_min, bounds_max)
  pad = 1.2
  shell_origin = [hall_min[0] - pad, hall_min[1] - pad, hall_min[2]]
  shell_size = [
    max(4.0, (hall_max[0] - hall_min[0]) + pad * 2.0),
    max(4.0, (hall_max[1] - hall_min[1]) + pad * 2.0),
    max(3.5, (hall_max[2] - hall_min[2]) + 0.8),
  ]

  layer_summary = [
    {
      "order": spec["order"],
      "id": spec["id"],
      "label": spec["label"],
      "color": spec["color"],
      "count": layer_counts.get(spec["order"], 0),
    }
    for spec in _LAYER_SPECS
    if layer_counts.get(spec["order"], 0) > 0
  ]

  # Pull real discipline check summary if build.json exists
  audit_items: list[dict[str, Any]] = []
  build_json_path = root / build_dir / "build.json"
  passed_targets = 0
  total_targets = 0
  if build_json_path.is_file():
    try:
      bj = json.loads(build_json_path.read_text(encoding="utf-8"))
      for t in bj.get("targets") or []:
        total_targets += 1
        if t.get("status") == "pass":
          passed_targets += 1
    except Exception:
      pass

  for ls in layer_summary:
    audit_items.append({
      "label": ls["label"],
      "count": ls["count"],
      "color": ls["color"],
      "status": "ok" if not violations else "warn",
    })

  kpis: dict[str, Any] = {
    "objects": len(objects),
    "racks": sum(1 for o in objects if o["category"] in {"rack", "plant", "genset"}),
    "mep_elements": sum(ls["count"] for ls in layer_summary if ls["order"] >= 3),
    "layers": len(layer_summary),
    "it_kw": 0.0,
    "hard_clashes": 0,
    "violations": len(violations),
    "unresolved": 0,
  }
  if total_targets > 0:
    kpis["targets_passed"] = f"{passed_targets}/{total_targets}"

  return {
    "schema_version": 1,
    "source_kind": "usd-scene",
    "project_name": proj_name,
    "scene_file": scene_file,
    "mode": "usd-coordinated",
    "verdict": "FAIL" if violations else "PASS",
    "hard_gate": not violations,
    "score_100": 0.0 if violations else 100.0,
    "diagnostic_score_100": 0.0 if violations else 100.0,
    "kpis": kpis,
    "layer_summary": layer_summary,
    "audit_items": audit_items,
    "violations": violations,
    "unresolved": [],
    "top_bottlenecks": [
      {
        "constraint_id": ls["id"].upper(),
        "domain": f"L{ls['order']}",
        "observed": f"{ls['count']} prims",
        "limit": "0 clashes",
        "unit": "",
        "margin_pct": 100.0,
        "status": "OK",
      }
      for ls in layer_summary[:6]
    ],
    "dimensions": {},
    "weights": {},
    "unsat_core": {"conflict_count": len(violations)},
    "shell": {"origin_m": shell_origin, "size_m": shell_size},
    "bounds_min": bounds_min,
    "bounds_max": bounds_max,
    "hall_bounds_min": hall_min,
    "hall_bounds_max": hall_max,
    "objects": objects,
    "markers": markers,
  }


def _build_scene_isolated_subprocess(
  root: Path,
  *,
  scene_file: str | None,
  judge_mode: str,
  fresh: bool,
) -> dict[str, Any]:
  script = (
    "import json, pathlib; "
    "from texsys.visual_diagnostics import build_diagnostic_scene; "
    "print(json.dumps(build_diagnostic_scene(pathlib.Path(%r), scene_file=%r, judge_mode=%r, fresh=%r)))"
    % (str(root), scene_file, judge_mode, fresh)
  )
  proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False, timeout=90)
  if proc.returncode != 0:
    raise ProjectError(f"Isolated scene build failed: {proc.stderr.strip() or proc.stdout.strip()}")
  return json.loads(proc.stdout)


def build_diagnostic_scene(
  project_root: Path | str,
  *,
  scene_file: str | None = None,
  judge_mode: str = "full",
  compare_before: Path | dict[str, Any] | None = None,
  fresh: bool = False,
  step_label: str | None = None,
) -> dict[str, Any]:
  """Build normalized diagnostic 3D scene + engineering HUD payload from authoritative sources."""
  root = Path(project_root).expanduser().resolve()
  if not root.is_dir():
    raise ProjectError(f"Project directory does not exist: {root}")

  try:
    if scene_file:
      scene = _build_usd_scene(root, scene_file)
    elif (root / "src" / "derived-design.json").is_file():
      scene = _build_derived_design_scene(root, judge_mode=judge_mode, fresh=fresh)
    elif (root / "src" / "grc-study.json").is_file():
      scene = _build_6domain_study_scene(root)
    else:
      usd_candidates = sorted((root / "build").rglob("*.usd*")) if (root / "build").is_dir() else []
      if usd_candidates:
        rel = usd_candidates[0].relative_to(root).as_posix()
        scene = _build_usd_scene(root, rel)
      else:
        raise ProjectError(
          f"No derived-design.json, grc-study.json, or USD scene found in {root}"
        )
  except ProjectError as error:
    if "already active" in str(error):
      scene = _build_scene_isolated_subprocess(
        root, scene_file=scene_file, judge_mode=judge_mode, fresh=fresh
      )
    else:
      raise

  if compare_before is not None:
    if isinstance(compare_before, dict):
      before_scene = compare_before
    else:
      before_path = Path(compare_before).expanduser().resolve()
      if before_path.is_dir():
        before_scene = build_diagnostic_scene(
          before_path, scene_file=scene_file, judge_mode=judge_mode, fresh=False
        )
      else:
        before_scene = json.loads(before_path.read_text(encoding="utf-8"))
    bk = before_scene.get("kpis") or {}
    ak = scene.get("kpis") or {}
    scene["before_delta"] = {
      "before_verdict": before_scene.get("verdict"),
      "after_verdict": scene.get("verdict"),
      "before_score_100": before_scene.get("score_100"),
      "after_score_100": scene.get("score_100"),
      "before_violations": bk.get("violations", 0),
      "after_violations": ak.get("violations", 0),
      "before_clashes": bk.get("hard_clashes", 0),
      "after_clashes": ak.get("hard_clashes", 0),
    }

  if step_label:
    scene["step_label"] = step_label
  return scene


def _object_color(obj: dict[str, Any], pal: dict[str, str]) -> str:
  status = str(obj.get("status") or "ok")
  if status == "violation":
    return pal["violation"]
  if status == "warning":
    return pal["warning"]
  cat = str(obj.get("category") or "").lower()
  disc = str(obj.get("discipline") or "").lower()
  if cat in {"column", "structure", "slab", "wall"} or disc == "structure":
    return pal["column"]
  if cat == "cdu":
    return pal["cdu"]
  if cat == "chiller":
    return pal["chiller"]
  if cat == "ups":
    return pal["ups"]
  if cat == "pipe":
    return pal["pipe"]
  if cat == "busway":
    return pal["busway"]
  if cat == "cable":
    return pal["cable"]
  if cat == "service_envelope":
    return pal["envelope"]
  if cat == "door_swing":
    return pal["door_ok"]
  if disc == "hvac":
    return pal["cdu"]
  if disc == "electrical":
    return pal["busway"]
  return pal["rack"]


def _project_point(
  pt: list[float],
  center: list[float],
  view: str,
  scale: float,
  cx: float,
  cy: float,
) -> tuple[float, float, float]:
  """Project 3D world point to 2D SVG screen coordinates plus depth key."""
  dx = pt[0] - center[0]
  dy = pt[1] - center[1]
  dz = pt[2] - center[2]
  if view == "top":
    sx = cx + dx * scale
    sy = cy - dy * scale
    depth = dz
  elif view == "front":
    sx = cx + dx * scale
    sy = cy - dz * scale
    depth = -dy
  else:
    # Classic technical isometric projection (z up)
    cos_a = math.cos(math.radians(30.0))
    sin_a = math.sin(math.radians(30.0))
    ix = (dx - dy) * cos_a
    iy = (dx + dy) * sin_a - dz * 0.92
    sx = cx + ix * scale
    sy = cy + iy * scale
    depth = dx + dy + dz * 0.5
  return sx, sy, depth


def _box_faces(ox: float, oy: float, oz: float, sx: float, sy: float, sz: float) -> tuple[list[list[float]], list[tuple[int, ...]]]:
  pts = [
    [ox, oy, oz],
    [ox + sx, oy, oz],
    [ox + sx, oy + sy, oz],
    [ox, oy + sy, oz],
    [ox, oy, oz + sz],
    [ox + sx, oy, oz + sz],
    [ox + sx, oy + sy, oz + sz],
    [ox, oy + sy, oz + sz],
  ]
  faces = [
    (4, 5, 6, 7),  # top
    (0, 1, 5, 4),  # front-y
    (1, 2, 6, 5),  # right-x
    (2, 3, 7, 6),  # back-y
    (3, 0, 4, 7),  # left-x
  ]
  return pts, faces


def _render_svg_viewport(
  scene: dict[str, Any],
  *,
  x0: float,
  y0: float,
  width: float,
  height: float,
  view: str,
  pal: dict[str, str],
  title: str,
) -> str:
  bmin = scene["bounds_min"]
  bmax = scene["bounds_max"]
  if view == "closeup" and scene.get("markers"):
    at = scene["markers"][0]["at"]
    center = [float(at[0]), float(at[1]), float(at[2])]
    span = max(4.5, min(9.0, max(bmax[0] - bmin[0], bmax[1] - bmin[1]) * 0.45))
    proj_view = "iso"
  else:
    center = [(bmin[i] + bmax[i]) * 0.5 for i in range(3)]
    span = max(4.0, math.hypot(bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2]))
    proj_view = view

  scale = min(width, height) * 0.72 / span
  cx = x0 + width * 0.5
  cy = y0 + height * 0.53

  parts: list[str] = [
    f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{width:.1f}" height="{height:.1f}" rx="12" '
    f'fill="{pal["canvas_bg"]}" stroke="{pal["hud_border"]}" stroke-width="1"/>',
    f'<text x="{x0 + 16:.1f}" y="{y0 + 26:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
    f'font-size="13" font-weight="700" fill="{pal["text_secondary"]}">{escape(title)}</text>',
  ]

  # Architectural wireframe shell
  shell = scene.get("shell") or {}
  so = shell.get("origin_m") or bmin
  ss = shell.get("size_m") or [10.0, 8.0, 4.5]
  s_pts, s_faces = _box_faces(so[0], so[1], so[2], ss[0], ss[1], ss[2])
  s_proj = [_project_point(p, center, proj_view, scale, cx, cy) for p in s_pts]
  # Floor plate
  floor_pts = " ".join(f"{s_proj[i][0]:.1f},{s_proj[i][1]:.1f}" for i in (0, 1, 2, 3))
  parts.append(
    f'<polygon points="{floor_pts}" fill="{pal["shell_fill"]}" fill-opacity="0.45" '
    f'stroke="{pal["shell_stroke"]}" stroke-width="1.1" stroke-dasharray="4 3"/>'
  )
  # Shell vertical edges & roof wireframe
  for a, b in ((0, 4), (1, 5), (2, 6), (3, 7), (4, 5), (5, 6), (6, 7), (7, 4)):
    parts.append(
      f'<line x1="{s_proj[a][0]:.1f}" y1="{s_proj[a][1]:.1f}" '
      f'x2="{s_proj[b][0]:.1f}" y2="{s_proj[b][1]:.1f}" '
      f'stroke="{pal["shell_stroke"]}" stroke-opacity="0.45" stroke-width="1" stroke-dasharray="3 3"/>'
    )

  draw_items: list[tuple[float, str]] = []
  for obj in scene.get("objects") or []:
    color = _object_color(obj, pal)
    ghost = bool(obj.get("ghost", False)) and obj.get("status") != "violation"
    fill_op = "0.22" if ghost else "0.84"
    stroke_w = "1.0" if ghost else "1.4"
    kind = obj.get("kind")

    if kind == "box":
      ox, oy, oz = obj["origin_m"]
      sx, sy, sz = obj["size_m"]
      pts, faces = _box_faces(ox, oy, oz, sx, sy, sz)
      proj = [_project_point(p, center, proj_view, scale, cx, cy) for p in pts]
      obj_depth = sum(p[2] for p in proj) / len(proj)
      if obj.get("status") == "violation":
        obj_depth += 50.0
      for face in faces:
        poly = " ".join(f"{proj[idx][0]:.1f},{proj[idx][1]:.1f}" for idx in face)
        f_depth = sum(proj[idx][2] for idx in face) / len(face) + (50.0 if obj.get("status") == "violation" else 0.0)
        draw_items.append((
          f_depth,
          f'<polygon points="{poly}" fill="{color}" fill-opacity="{fill_op}" '
          f'stroke="{pal["text_primary"] if obj.get("status") == "violation" else color}" '
          f'stroke-opacity="0.9" stroke-width="{stroke_w}"/>',
        ))
      if not ghost or obj.get("status") == "violation":
        tx, ty, _ = _project_point([ox + sx * 0.5, oy + sy * 0.5, oz + sz], center, proj_view, scale, cx, cy)
        draw_items.append((
          obj_depth + 100.0,
          f'<text x="{tx:.1f}" y="{ty - 4:.1f}" text-anchor="middle" '
          f'font-family="ui-monospace,SFMono-Regular,monospace" font-size="9.5" font-weight="700" '
          f'fill="{pal["text_primary"]}">{escape(str(obj.get("id", "")))}</text>',
        ))

    elif kind == "cylinder":
      p0 = _project_point(obj["p0_m"], center, proj_view, scale, cx, cy)
      p1 = _project_point(obj["p1_m"], center, proj_view, scale, cx, cy)
      stroke_px = max(3.5, float(obj.get("radius_m", 0.06)) * scale * 2.0)
      depth = (p0[2] + p1[2]) * 0.5 + (50.0 if obj.get("status") == "violation" else 10.0)
      draw_items.append((
        depth,
        f'<line x1="{p0[0]:.1f}" y1="{p0[1]:.1f}" x2="{p1[0]:.1f}" y2="{p1[1]:.1f}" '
        f'stroke="{color}" stroke-width="{stroke_px:.1f}" stroke-linecap="round" stroke-opacity="0.92"/>',
      ))

    elif kind == "prism":
      z = float(obj.get("z_m", 0.04))
      pts_3d = [[pt[0], pt[1], z] for pt in (obj.get("points_2d") or [])]
      if len(pts_3d) >= 3:
        proj = [_project_point(p, center, proj_view, scale, cx, cy) for p in pts_3d]
        poly = " ".join(f"{p[0]:.1f},{p[1]:.1f}" for p in proj)
        depth = sum(p[2] for p in proj) / len(proj)
        draw_items.append((
          depth,
          f'<polygon points="{poly}" fill="{color}" fill-opacity="0.24" '
          f'stroke="{color}" stroke-width="1.5" stroke-dasharray="4 2"/>',
        ))

    elif kind == "polyline":
      pts_3d = obj.get("points_m") or []
      if len(pts_3d) >= 2:
        proj = [_project_point(p, center, proj_view, scale, cx, cy) for p in pts_3d]
        path_pts = " ".join(f"{p[0]:.1f},{p[1]:.1f}" for p in proj)
        depth = sum(p[2] for p in proj) / len(proj) + 8.0
        draw_items.append((
          depth,
          f'<polyline points="{path_pts}" fill="none" stroke="{color}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
        ))

    elif kind == "mesh":
      pts_3d = obj.get("points") or []
      if pts_3d:
        xs = [float(p[0]) for p in pts_3d]
        ys = [float(p[1]) for p in pts_3d]
        zs = [float(p[2]) for p in pts_3d]
        b_pts, b_faces = _box_faces(
          min(xs), min(ys), min(zs),
          max(0.05, max(xs) - min(xs)), max(0.05, max(ys) - min(ys)), max(0.05, max(zs) - min(zs)),
        )
        proj = [_project_point(p, center, proj_view, scale, cx, cy) for p in b_pts]
        for face in b_faces:
          poly = " ".join(f"{proj[idx][0]:.1f},{proj[idx][1]:.1f}" for idx in face)
          f_depth = sum(proj[idx][2] for idx in face) / len(face)
          draw_items.append((
            f_depth,
            f'<polygon points="{poly}" fill="{color}" fill-opacity="{fill_op}" stroke="{color}" stroke-width="{stroke_w}"/>',
          ))

  draw_items.sort(key=lambda item: item[0])
  parts.extend(svg for _, svg in draw_items)

  # Render violation callout markers & clash vectors on top
  for m in scene.get("markers") or []:
    mx, my, _ = _project_point(m["at"], center, proj_view, scale, cx, cy)
    if m.get("kind") == "clash_pair":
      fx, fy, _ = _project_point(m["from"], center, proj_view, scale, cx, cy)
      tx, ty, _ = _project_point(m["to"], center, proj_view, scale, cx, cy)
      parts.append(
        f'<line x1="{fx:.1f}" y1="{fy:.1f}" x2="{tx:.1f}" y2="{ty:.1f}" '
        f'stroke="{pal["violation"]}" stroke-width="2.2" stroke-dasharray="5 3"/>'
      )
    parts.append(
      f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="7" fill="{pal["violation"]}" stroke="#ffffff" stroke-width="2"/>'
    )
    lbl = str(m.get("label") or "")[:28]
    parts.append(
      f'<rect x="{mx + 10:.1f}" y="{my - 12:.1f}" width="{max(64, len(lbl) * 6.8 + 12):.1f}" height="20" rx="4" '
      f'fill="{pal["violation"]}"/>'
    )
    parts.append(
      f'<text x="{mx + 16:.1f}" y="{my + 2:.1f}" font-family="ui-monospace,SFMono-Regular,monospace" '
      f'font-size="10" font-weight="700" fill="#ffffff">{escape(lbl)}</text>'
    )

  return "\n".join(parts)


def _render_hud_svg(
  scene: dict[str, Any],
  *,
  x0: float,
  y0: float,
  width: float,
  height: float,
  pal: dict[str, str],
) -> str:
  verdict = str(scene.get("verdict") or "FAIL").upper()
  v_color = pal["pass"] if verdict == "PASS" else (pal["warning"] if verdict == "INDETERMINATE" else pal["violation"])
  kpis = scene.get("kpis") or {}
  delta = scene.get("before_delta")

  lines: list[str] = [
    f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{width:.1f}" height="{height:.1f}" rx="14" '
    f'fill="{pal["hud_bg"]}" fill-opacity="0.96" stroke="{pal["hud_border"]}" stroke-width="1.2"/>',
    f'<rect x="{x0 + 20:.1f}" y="{y0 + 20:.1f}" width="84" height="24" rx="6" fill="{v_color}"/>',
    f'<text x="{x0 + 62:.1f}" y="{y0 + 36:.1f}" text-anchor="middle" font-family="ui-sans-serif,system-ui,sans-serif" '
    f'font-size="12" font-weight="800" fill="#ffffff">{escape(verdict)}</text>',
    f'<text x="{x0 + 114:.1f}" y="{y0 + 37:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
    f'font-size="15" font-weight="800" fill="{pal["text_primary"]}">{escape(str(scene.get("project_name", "texsys")))}</text>',
    f'<text x="{x0 + 20:.1f}" y="{y0 + 62:.1f}" font-family="ui-monospace,SFMono-Regular,monospace" '
    f'font-size="11" fill="{pal["text_muted"]}">mode={escape(str(scene.get("mode", "full")))} · '
    f'kind={escape(str(scene.get("source_kind", "")))}</text>',
  ]

  # KPI grid (4 metrics)
  kpi_items = [
    ("OBJECTS", str(kpis.get("objects", 0))),
    ("IT LOAD", f"{kpis.get('it_kw', 0)} kW"),
    ("VIOLATIONS", str(kpis.get("violations", 0))),
    ("5D SCORE", f"{float(scene.get('score_100', 0.0)):.2f}"),
  ]
  kw = (width - 52) / 4.0
  ky = y0 + 78
  for idx, (k_lbl, k_val) in enumerate(kpi_items):
    kx = x0 + 20 + idx * (kw + 4)
    lines.append(
      f'<rect x="{kx:.1f}" y="{ky:.1f}" width="{kw:.1f}" height="52" rx="8" fill="{pal["canvas_bg"]}" '
      f'stroke="{pal["hud_border"]}" stroke-width="1"/>'
    )
    lines.append(
      f'<text x="{kx + 8:.1f}" y="{ky + 24:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
      f'font-size="15" font-weight="800" fill="{pal["text_primary"]}">{escape(k_val)}</text>'
    )
    lines.append(
      f'<text x="{kx + 8:.1f}" y="{ky + 42:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
      f'font-size="9" font-weight="700" fill="{pal["text_muted"]}">{escape(k_lbl)}</text>'
    )

  cur_y = ky + 68
  if isinstance(delta, dict):
    lines.append(
      f'<rect x="{x0 + 20:.1f}" y="{cur_y:.1f}" width="{width - 40:.1f}" height="40" rx="8" '
      f'fill="{pal["pass"] if delta.get("after_verdict") == "PASS" else pal["warning"]}" fill-opacity="0.14" '
      f'stroke="{pal["pass"] if delta.get("after_verdict") == "PASS" else pal["warning"]}" stroke-width="1"/>'
    )
    delta_txt = (
      f"DELTA: {delta.get('before_verdict')} -> {delta.get('after_verdict')} | "
      f"Violations {delta.get('before_violations')} -> {delta.get('after_violations')} | "
      f"Score {delta.get('before_score_100')} -> {delta.get('after_score_100')}"
    )
    lines.append(
      f'<text x="{x0 + 30:.1f}" y="{cur_y + 24:.1f}" font-family="ui-monospace,SFMono-Regular,monospace" '
      f'font-size="10.5" font-weight="700" fill="{pal["text_primary"]}">{escape(delta_txt)}</text>'
    )
    cur_y += 54

  # Diagnostics / Bottlenecks list
  lines.append(
    f'<text x="{x0 + 20:.1f}" y="{cur_y + 12:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
    f'font-size="11.5" font-weight="800" fill="{pal["text_secondary"]}">VERIFICATION &amp; BOTTLENECKS</text>'
  )
  cur_y += 24
  viols = list(scene.get("violations") or [])
  if viols:
    for v in viols[:5]:
      msg = f"{v.get('rule', 'FAIL')}: {v.get('message', '')}"[:62]
      lines.append(
        f'<circle cx="{x0 + 26:.1f}" cy="{cur_y + 6:.1f}" r="4" fill="{pal["violation"]}"/>'
      )
      lines.append(
        f'<text x="{x0 + 38:.1f}" y="{cur_y + 10:.1f}" font-family="ui-monospace,SFMono-Regular,monospace" '
        f'font-size="10" fill="{pal["text_primary"]}">{escape(msg)}</text>'
      )
      cur_y += 20
  else:
    lines.append(
      f'<circle cx="{x0 + 26:.1f}" cy="{cur_y + 6:.1f}" r="4" fill="{pal["pass"]}"/>'
    )
    lines.append(
      f'<text x="{x0 + 38:.1f}" y="{cur_y + 10:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
      f'font-size="10.5" font-weight="700" fill="{pal["pass"]}">All hard physics, BVH 3D &amp; rule gates passed</text>'
    )
    cur_y += 22

  for b in (scene.get("top_bottlenecks") or [])[:4]:
    st = str(b.get("status") or "OK")
    st_col = pal["pass"] if st == "OK" else (pal["violation"] if st == "FAIL" else pal["warning"])
    b_txt = f"{b.get('constraint_id')}: {b.get('observed')} {b.get('unit', '')} (limit {b.get('limit')}, margin {float(b.get('margin_pct', 0.0)):+.1f}%)"[:62]
    lines.append(f'<circle cx="{x0 + 26:.1f}" cy="{cur_y + 6:.1f}" r="3.5" fill="{st_col}"/>')
    lines.append(
      f'<text x="{x0 + 38:.1f}" y="{cur_y + 10:.1f}" font-family="ui-monospace,SFMono-Regular,monospace" '
      f'font-size="9.8" fill="{pal["text_secondary"]}">{escape(b_txt)}</text>'
    )
    cur_y += 18

  # 5D valuation horizontal bars
  dims = scene.get("dimensions") or {}
  if dims and cur_y + 120 < y0 + height - 28:
    cur_y += 10
    lines.append(
      f'<text x="{x0 + 20:.1f}" y="{cur_y + 12:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
      f'font-size="11.5" font-weight="800" fill="{pal["text_secondary"]}">5D VALUATION PROFILE</text>'
    )
    cur_y += 22
    bar_w = width - 190
    for key, dim in dims.items():
      sc = max(0.0, min(100.0, float(dim.get("score_100", 0.0))))
      label = _DIMENSION_LABELS.get(key, key)
      lines.append(
        f'<text x="{x0 + 20:.1f}" y="{cur_y + 10:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
        f'font-size="10" fill="{pal["text_secondary"]}">{escape(label)}</text>'
      )
      bx = x0 + 132
      lines.append(
        f'<rect x="{bx:.1f}" y="{cur_y + 2:.1f}" width="{bar_w:.1f}" height="8" rx="4" fill="{pal["bar_track"]}"/>'
      )
      lines.append(
        f'<rect x="{bx:.1f}" y="{cur_y + 2:.1f}" width="{bar_w * (sc / 100.0):.1f}" height="8" rx="4" fill="{pal["pipe"]}"/>'
      )
      lines.append(
        f'<text x="{bx + bar_w + 8:.1f}" y="{cur_y + 10:.1f}" font-family="ui-monospace,SFMono-Regular,monospace" '
        f'font-size="10" font-weight="700" fill="{pal["text_primary"]}">{sc:.1f}</text>'
      )
      cur_y += 20

  # Footer
  lines.append(
    f'<text x="{x0 + 20:.1f}" y="{y0 + height - 16:.1f}" font-family="ui-sans-serif,system-ui,sans-serif" '
    f'font-size="9.5" fill="{pal["text_muted"]}">TexSys Diagnostic View · Concept / Synthetic Benchmark · Not for Construction</text>'
  )
  return "\n".join(lines)


def render_diagnostic_svg(
  scene: dict[str, Any],
  *,
  view: str = "composite",
  theme: str = "light",
  show_hud: bool = True,
  width: int = 1600,
  height: int = 920,
) -> str:
  """Render a deterministic, dependency-free vector SVG diagnostic view."""
  if view not in VALID_VIEWS:
    raise ProjectError(f"Unsupported diagnostic view {view!r}; expected one of {VALID_VIEWS}.")
  if theme not in VALID_THEMES:
    raise ProjectError(f"Unsupported diagnostic theme {theme!r}; expected one of {VALID_THEMES}.")

  pal = _THEME_PALETTES[theme]
  parts: list[str] = [
    f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
    f'<rect width="{width}" height="{height}" fill="{pal["bg"]}"/>',
  ]

  top_offset = 18.0
  step_label = scene.get("step_label")
  if step_label:
    parts.append(
      f'<rect x="20" y="14" width="{width - 40}" height="34" rx="8" fill="{pal["hud_bg"]}" stroke="{pal["hud_border"]}"/>'
    )
    parts.append(
      f'<text x="36" y="36" font-family="ui-monospace,SFMono-Regular,monospace" font-size="13" font-weight="700" '
      f'fill="{pal["text_primary"]}">{escape(str(step_label))}</text>'
    )
    top_offset = 58.0

  hud_w = 500.0 if show_hud else 0.0
  gap = 18.0
  canvas_x = 20.0 + (hud_w + gap if show_hud else 0.0)
  canvas_w = width - canvas_x - 20.0
  canvas_h = height - top_offset - 20.0

  if show_hud:
    parts.append(_render_hud_svg(scene, x0=20.0, y0=top_offset, width=hud_w, height=canvas_h, pal=pal))

  if view == "composite":
    main_h = canvas_h * 0.64
    sub_h = canvas_h - main_h - 14.0
    sub_w = (canvas_w - 14.0) * 0.5
    parts.append(_render_svg_viewport(
      scene, x0=canvas_x, y0=top_offset, width=canvas_w, height=main_h,
      view="iso", pal=pal, title="3D DIAGNOSTIC ISOMETRIC",
    ))
    parts.append(_render_svg_viewport(
      scene, x0=canvas_x, y0=top_offset + main_h + 14.0, width=sub_w, height=sub_h,
      view="top", pal=pal, title="PLAN VIEW (TOP)",
    ))
    parts.append(_render_svg_viewport(
      scene, x0=canvas_x + sub_w + 14.0, y0=top_offset + main_h + 14.0, width=sub_w, height=sub_h,
      view="closeup", pal=pal, title="VIOLATION CLOSEUP",
    ))
  else:
    parts.append(_render_svg_viewport(
      scene, x0=canvas_x, y0=top_offset, width=canvas_w, height=canvas_h,
      view=view, pal=pal, title=f"DIAGNOSTIC VIEW ({view.upper()})",
    ))

  parts.append("</svg>\n")
  return "\n".join(parts)


def render_diagnostic_png(
  scene: dict[str, Any],
  output_path: Path | str,
  *,
  view: str = "composite",
  theme: str = "light",
  style: str = "diagnostic",
  show_hud: bool = True,
  width: int = 1920,
  height: int = 1080,
) -> Path:
  """Render high-fidelity 3D WebGL PNG using local Three.js and headless Chromium."""
  out = Path(output_path).expanduser().resolve()
  out.parent.mkdir(parents=True, exist_ok=True)
  if not HEADLESS_RENDER_SCRIPT.is_file():
    raise ProjectError(f"Missing headless renderer helper: {HEADLESS_RENDER_SCRIPT}")
  node_bin = _find_js_runtime()
  if not node_bin:
    raise ProjectError("Bun or Node.js is required for PNG WebGL rendering; pass --format svg instead.")

  with tempfile.TemporaryDirectory(prefix="texsys-vis-") as tmp_dir:
    scene_json = Path(tmp_dir) / "diagnostic-scene.json"
    scene_json.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run(
      [
        node_bin,
        str(HEADLESS_RENDER_SCRIPT),
        "--scene", str(scene_json),
        "--output", str(out),
        "--view", view,
        "--theme", theme,
        "--style", style,
        "--width", str(width),
        "--height", str(height),
        "--hud", "1" if show_hud else "0",
      ],
      cwd=REPO_ROOT,
      capture_output=True,
      text=True,
      check=False,
      timeout=120,
    )
    if proc.returncode != 0 or not out.is_file():
      raise ProjectError(
        f"Headless 3D PNG render failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
      )
  return out


def render_diagnostic_view(
  project_root: Path | str,
  *,
  output_path: Path | str | None = None,
  view: str = "composite",
  theme: str = "light",
  fmt: str = "png",
  style: str = "diagnostic",
  show_hud: bool = True,
  scene_file: str | None = None,
  judge_mode: str = "full",
  compare_before: Path | dict[str, Any] | None = None,
  fresh: bool = False,
  step_label: str | None = None,
  width: int = 1920,
  height: int = 1080,
) -> dict[str, Any]:
  """Build diagnostic scene and render to PNG or offline vector SVG."""
  if fmt not in VALID_FORMATS:
    raise ProjectError(f"Unsupported format {fmt!r}; expected 'png' or 'svg'.")
  if view not in VALID_VIEWS:
    raise ProjectError(f"Unsupported view {view!r}; expected {VALID_VIEWS}.")
  if theme not in VALID_THEMES:
    raise ProjectError(f"Unsupported theme {theme!r}; expected {VALID_THEMES}.")
  if style not in VALID_STYLES:
    raise ProjectError(f"Unsupported style {style!r}; expected {VALID_STYLES}.")

  root = Path(project_root).expanduser().resolve()
  scene = build_diagnostic_scene(
    root,
    scene_file=scene_file,
    judge_mode=judge_mode,
    compare_before=compare_before,
    fresh=fresh,
    step_label=step_label,
  )

  if output_path is None:
    out_dir = root / "build" / "visual-diagnostics"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"diagnostic-{view}-{theme}.{fmt}"
  else:
    out = Path(output_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

  actual_format = fmt
  if fmt == "svg":
    svg_view = "iso" if view in {"hero", "corridor"} else view
    out.write_text(
      render_diagnostic_svg(scene, view=svg_view, theme=theme, show_hud=show_hud),
      encoding="utf-8",
    )
  else:
    render_diagnostic_png(
      scene, out, view=view, theme=theme, style=style, show_hud=show_hud, width=width, height=height,
    )

  return {
    "schema_version": 1,
    "project_name": scene["project_name"],
    "source_kind": scene["source_kind"],
    "verdict": scene["verdict"],
    "hard_gate": scene["hard_gate"],
    "score_100": scene["score_100"],
    "kpis": scene["kpis"],
    "violations": scene["violations"],
    "unresolved": scene["unresolved"],
    "markers_count": len(scene.get("markers") or []),
    "view": view,
    "theme": theme,
    "style": style,
    "format": actual_format,
    "output_path": str(out),
  }


def render_cinematic_video(
  project_root: Path | str,
  output_path: Path | str,
  *,
  scene_file: str | None = None,
  view: str = "hero",
  theme: str = "light",
  style: str = "showcase",
  show_hud: bool = True,
  duration_sec: float = 12.0,
  fps: int = 30,
  width: int = 1920,
  height: int = 1080,
  judge_mode: str = "full",
) -> dict[str, Any]:
  """Render a smooth progressive discipline-growth + camera-orbit 1080p MP4 showcase video."""
  if view not in VALID_VIEWS:
    raise ProjectError(f"Unsupported view {view!r}; expected {VALID_VIEWS}.")
  if theme not in VALID_THEMES:
    raise ProjectError(f"Unsupported theme {theme!r}; expected {VALID_THEMES}.")
  if style not in VALID_STYLES:
    raise ProjectError(f"Unsupported style {style!r}; expected {VALID_STYLES}.")
  if not HEADLESS_RENDER_SCRIPT.is_file():
    raise ProjectError(f"Missing headless renderer helper: {HEADLESS_RENDER_SCRIPT}")
  node_bin = _find_js_runtime()
  ffmpeg_bin = shutil.which("ffmpeg")
  if not node_bin:
    raise ProjectError("Bun or Node.js is required for cinematic video rendering.")
  if not ffmpeg_bin:
    raise ProjectError("ffmpeg executable not found on PATH.")

  root = Path(project_root).expanduser().resolve()
  scene = build_diagnostic_scene(root, scene_file=scene_file, judge_mode=judge_mode)
  out = Path(output_path).expanduser().resolve()
  out.parent.mkdir(parents=True, exist_ok=True)
  total_frames = max(2, int(round(max(0.5, duration_sec) * max(1, fps))))

  with tempfile.TemporaryDirectory(prefix="texsys-anim-") as tmp_dir:
    tmp_path = Path(tmp_dir)
    scene_json = tmp_path / "scene.json"
    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    scene_json.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")

    proc = subprocess.run(
      [
        node_bin,
        str(HEADLESS_RENDER_SCRIPT),
        "--scene", str(scene_json),
        "--output", str(frames_dir),
        "--view", view,
        "--theme", theme,
        "--style", style,
        "--width", str(width),
        "--height", str(height),
        "--hud", "1" if show_hud else "0",
        "--animate", "1",
        "--frames", str(total_frames),
      ],
      cwd=REPO_ROOT,
      capture_output=True,
      text=True,
      check=False,
      timeout=max(180, total_frames * 2),
    )
    if proc.returncode != 0:
      raise ProjectError(
        f"Headless animation frame capture failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
      )

    ff_proc = subprocess.run(
      [
        ffmpeg_bin,
        "-y",
        "-framerate", str(fps),
        "-i", str(frames_dir / "frame_%04d.jpg"),
        "-c:v", "libx264",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(out),
      ],
      capture_output=True,
      text=True,
      check=False,
      timeout=180,
    )
    if ff_proc.returncode != 0 or not out.is_file():
      raise ProjectError(f"ffmpeg animation encode failed: {ff_proc.stderr.strip()}")

  return {
    "schema_version": 1,
    "project_name": scene["project_name"],
    "objects": scene["kpis"].get("objects", 0),
    "frames": total_frames,
    "fps": fps,
    "duration_sec": round(total_frames / max(1, fps), 2),
    "output_path": str(out),
    "bytes": out.stat().st_size,
  }


def render_replay_video(
  frames_dir: Path | str,
  output_path: Path | str,
  *,
  fps: float = 1.5,
) -> dict[str, Any]:
  """Compile ordered step PNG frames in frames_dir into a playable H.264 MP4 video."""
  src_dir = Path(frames_dir).expanduser().resolve()
  if not src_dir.is_dir():
    raise ProjectError(f"Frames directory does not exist: {src_dir}")
  frames = sorted(p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() == ".png")
  if not frames:
    raise ProjectError(f"No .png frames found in {src_dir}")
  ffmpeg_bin = shutil.which("ffmpeg")
  if not ffmpeg_bin:
    raise ProjectError("ffmpeg executable not found on PATH.")

  out = Path(output_path).expanduser().resolve()
  out.parent.mkdir(parents=True, exist_ok=True)

  with tempfile.TemporaryDirectory(prefix="texsys-ffmpeg-") as tmp_dir:
    concat_file = Path(tmp_dir) / "frames.txt"
    duration = max(0.25, 1.0 / max(fps, 0.1))
    lines: list[str] = []
    for frame in frames:
      lines.append(f"file '{frame.as_posix()}'")
      lines.append(f"duration {duration:.3f}")
    # Repeat last frame per ffmpeg concat demuxer contract
    lines.append(f"file '{frames[-1].as_posix()}'")
    concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    proc = subprocess.run(
      [
        ffmpeg_bin,
        "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat_file),
        "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
        "-c:v", "libx264",
        "-r", "24",
        "-movflags", "+faststart",
        str(out),
      ],
      capture_output=True,
      text=True,
      check=False,
      timeout=120,
    )
    if proc.returncode != 0 or not out.is_file():
      raise ProjectError(f"ffmpeg replay compile failed: {proc.stderr.strip()}")

  return {
    "schema_version": 1,
    "frame_count": len(frames),
    "fps": fps,
    "output_path": str(out),
    "bytes": out.stat().st_size,
  }
