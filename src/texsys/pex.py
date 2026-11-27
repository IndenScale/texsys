"""Parasitic Extraction (PEX), LVS alignment, and non-destructive schematic back-annotation.

Extracts physical parasitics (length, bends/minor losses, elevation delta, water volume,
electrical impedance/voltage drop, optical attenuation) from 3D spatial routing sources
and aligns them against SDL logical topologies without mutating authoritative SDL files.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.formal import _load_json
from texsys.project import ProjectError, inspect_project

PEX_SCHEMA_VERSION = 1

_DISCIPLINE_HYDRAULIC = {"hvac", "hydraulic", "fws", "tcs", "chilled-water", "cooling-water", "piping"}
_DISCIPLINE_ELECTRICAL = {"electrical", "power", "lv", "mv"}
_DISCIPLINE_OPTICAL = {"optical", "fiber", "telecom"}

_DEFAULT_CU_RESISTIVITY_OHM_M = 1.724e-8
_DEFAULT_AL_RESISTIVITY_OHM_M = 2.82e-8
_DEFAULT_REACTANCE_OHM_PER_M = 8.0e-5
_DEFAULT_FIBER_ATTENUATION_DB_PER_KM = 0.35
_DEFAULT_CONNECTOR_LOSS_DB = 0.3
_DEFAULT_SPLICE_LOSS_DB = 0.1
_CONTINUITY_TOLERANCE_M = 0.05
_BEND_ANGLE_THRESHOLD_DEG = 15.0
_NOMINAL_BUDGET_TOLERANCE = 0.15  # +15% envelope when only nominal assumed value exists


@dataclass(frozen=True)
class PexExtractionResult:
  status: str  # "pass" | "fail" | "indeterminate"
  artifacts: tuple[Path, ...]
  index_path: Path
  payloads: tuple[dict[str, Any], ...]


def _utc_now() -> str:
  return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _vec_sub(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
  return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _vec_len(v: tuple[float, float, float]) -> float:
  return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _point3(raw: Any, label: str) -> tuple[float, float, float]:
  if not isinstance(raw, (list, tuple)) or len(raw) != 3:
    raise ProjectError(f"PEX routing point must be a 3D coordinate [x, y, z]: {label}")
  coords = []
  for v in raw:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
      raise ProjectError(f"PEX routing coordinate must be a finite number: {label}")
    coords.append(float(v))
  return (coords[0], coords[1], coords[2])


def _angle_deg(v1: tuple[float, float, float], v2: tuple[float, float, float]) -> float:
  l1, l2 = _vec_len(v1), _vec_len(v2)
  if l1 <= 1e-12 or l2 <= 1e-12:
    return 0.0
  cos_a = (v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]) / (l1 * l2)
  cos_a = max(-1.0, min(1.0, cos_a))
  return math.degrees(math.acos(cos_a))


def _discover_routing_files(root: Path, source_dir: str, routing_file: str | None = None) -> list[Path]:
  if routing_file:
    candidate = (root / routing_file).resolve()
    if not candidate.is_file():
      raise ProjectError(f"Routing file not found: {routing_file}")
    return [candidate]
  src = root / source_dir
  if not src.is_dir():
    return []
  found: list[Path] = []
  for pattern in ("*.routing.json", "routing.json", "*.placement.json", "*.ir.json"):
    for path in sorted(src.glob(pattern)):
      if not path.is_file() or path in found:
        continue
      try:
        data = _load_json(path.read_text(encoding="utf-8"))
      except (OSError, ValueError):
        continue
      if isinstance(data, dict) and isinstance(data.get("routes"), list):
        found.append(path)
  return found


def _sdl_instance_info(sdl: dict[str, Any]) -> tuple[str, dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
  root_name = sdl.get("root", "")
  components = sdl.get("components", {})
  if not isinstance(components, dict) or root_name not in components:
    raise ProjectError("SDL document is missing a valid root component.")
  root_comp = components[root_name]
  instances = root_comp.get("instances", {})
  if not isinstance(instances, dict):
    instances = {}
  return root_name, components, instances


def _is_routable_sdl_instance(
  inst_name: str,
  inst_data: dict[str, Any],
  components: dict[str, dict[str, Any]],
) -> bool:
  comp_name = inst_data.get("component")
  comp_def = components.get(comp_name, {}) if isinstance(comp_name, str) else {}
  if not isinstance(comp_def, dict):
    return False
  if isinstance(inst_data.get("geometry_budget"), dict) or isinstance(comp_def.get("geometry_budget"), dict):
    return True
  behavior = comp_def.get("behavior", {})
  if isinstance(behavior, dict):
    ref = str(behavior.get("reference", "")).lower()
    if any(token in ref for token in ("pipe", "cable", "duct", "fiber", "conduit")):
      return True
    params = behavior.get("parameters", {})
    if isinstance(params, dict) and "length_m" in params:
      return True
  if any(token in str(comp_name).lower() for token in ("pipe", "cable", "duct", "fiber")):
    return True
  return False


def _resolve_sdl_param(
  inst_name: str,
  inst_data: dict[str, Any],
  components: dict[str, dict[str, Any]],
  root_name: str,
  param_name: str,
) -> tuple[float | None, str | None, str | None, str | None]:
  """Return (value, unit, state, json_pointer) for a parameter on instance or its definition."""
  inst_params = inst_data.get("parameters", {})
  if isinstance(inst_params, dict) and param_name in inst_params:
    entry = inst_params[param_name]
    if isinstance(entry, dict) and isinstance(entry.get("value"), (int, float)):
      ptr = f"/components/{root_name}/instances/{inst_name}/parameters/{param_name}"
      return float(entry["value"]), entry.get("unit"), entry.get("state"), ptr
  comp_name = inst_data.get("component")
  comp_def = components.get(comp_name, {}) if isinstance(comp_name, str) else {}
  comp_params = comp_def.get("behavior", {}).get("parameters", {}) if isinstance(comp_def, dict) else {}
  if isinstance(comp_params, dict) and param_name in comp_params:
    entry = comp_params[param_name]
    if isinstance(entry, dict) and isinstance(entry.get("value"), (int, float)):
      ptr = f"/components/{comp_name}/behavior/parameters/{param_name}"
      return float(entry["value"]), entry.get("unit"), entry.get("state"), ptr
  return None, None, None, None


def _resolve_geometry_budget(
  inst_name: str,
  inst_data: dict[str, Any],
  components: dict[str, dict[str, Any]],
  root_name: str,
) -> tuple[dict[str, dict[str, Any]], str | None]:
  """Merge definition-level and instance-level geometry_budget declarations."""
  comp_name = inst_data.get("component")
  comp_def = components.get(comp_name, {}) if isinstance(comp_name, str) else {}
  merged: dict[str, dict[str, Any]] = {}
  ptr_base: str | None = None
  if isinstance(comp_def, dict) and isinstance(comp_def.get("geometry_budget"), dict):
    for k, v in comp_def["geometry_budget"].items():
      if isinstance(v, dict):
        merged[k] = dict(v)
    ptr_base = f"/components/{comp_name}/geometry_budget"
  if isinstance(inst_data.get("geometry_budget"), dict):
    for k, v in inst_data["geometry_budget"].items():
      if isinstance(v, dict):
        merged[k] = {**merged.get(k, {}), **v}
    ptr_base = f"/components/{root_name}/instances/{inst_name}/geometry_budget"
  return merged, ptr_base


def _extract_segments_from_route(
  route: dict[str, Any],
  route_index: int,
  rel_routing_file: str,
) -> tuple[list[dict[str, Any]], bool, list[str]]:
  """Normalize either `waypoints` or explicit `segments` into geometric segments and check continuity."""
  net_id = str(route.get("net_id") or route.get("id") or f"route-{route_index}")
  base_prim = str(route.get("prim_path") or f"/World/PEX/{net_id}")
  segments_raw = route.get("segments")
  waypoints_raw = route.get("waypoints")
  out_segments: list[dict[str, Any]] = []
  open_gaps: list[str] = []

  if isinstance(segments_raw, list) and segments_raw:
    prev_end: tuple[float, float, float] | None = None
    prev_dir: tuple[float, float, float] | None = None
    for idx, seg in enumerate(segments_raw):
      if not isinstance(seg, dict):
        continue
      seg_id = str(seg.get("id") or seg.get("segment_id") or f"{net_id}-seg-{idx + 1:02d}")
      p_start = _point3(seg.get("start"), f"{net_id}.segments[{idx}].start")
      p_end = _point3(seg.get("end"), f"{net_id}.segments[{idx}].end")
      vec = _vec_sub(p_end, p_start)
      length = _vec_len(vec)
      if prev_end is not None:
        gap = _vec_len(_vec_sub(p_start, prev_end))
        if gap > _CONTINUITY_TOLERANCE_M:
          open_gaps.append(f"{seg_id}: discontinuity gap {gap:.3f} m (> {_CONTINUITY_TOLERANCE_M} m)")
      bend_angle = _angle_deg(prev_dir, vec) if prev_dir is not None else 0.0
      auto_bends = 1 if bend_angle >= _BEND_ANGLE_THRESHOLD_DEG else 0
      explicit_bends = int(seg.get("bends", 0)) if isinstance(seg.get("bends"), (int, float)) else 0
      bends = max(auto_bends, explicit_bends)
      k_bend = (0.9 * min(bend_angle, 180.0) / 90.0) if auto_bends else (0.9 * explicit_bends)
      fittings_k = float(seg.get("fittings_k", 0.0)) if isinstance(seg.get("fittings_k"), (int, float)) else 0.0
      prim_path = str(seg.get("prim_path") or f"{base_prim}/Seg_{idx + 1:02d}")
      source_ref = f"{rel_routing_file}#/routes/{route_index}/segments/{idx}"
      out_segments.append(
        {
          "segment_id": seg_id,
          "prim_path": prim_path,
          "source_ref": source_ref,
          "start": list(p_start),
          "end": list(p_end),
          "length_m": round(length, 6),
          "elevation_delta_m": round(p_end[2] - p_start[2], 6),
          "bend_angle_deg": round(bend_angle, 2),
          "bends": bends,
          "k_factor": round(k_bend + fittings_k, 4),
          "diameter_m": float(seg["diameter_m"]) if isinstance(seg.get("diameter_m"), (int, float)) else None,
        }
      )
      prev_end = p_end
      if length > 1e-12:
        prev_dir = vec
  elif isinstance(waypoints_raw, list) and len(waypoints_raw) >= 2:
    pts = [_point3(p, f"{net_id}.waypoints[{i}]") for i, p in enumerate(waypoints_raw)]
    prev_dir = None
    for idx in range(len(pts) - 1):
      p_start, p_end = pts[idx], pts[idx + 1]
      vec = _vec_sub(p_end, p_start)
      length = _vec_len(vec)
      bend_angle = _angle_deg(prev_dir, vec) if prev_dir is not None else 0.0
      bends = 1 if bend_angle >= _BEND_ANGLE_THRESHOLD_DEG else 0
      k_bend = (0.9 * min(bend_angle, 180.0) / 90.0) if bends else 0.0
      seg_id = f"{net_id}-seg-{idx + 1:02d}"
      prim_path = f"{base_prim}/Seg_{idx + 1:02d}"
      source_ref = f"{rel_routing_file}#/routes/{route_index}/waypoints/{idx}"
      out_segments.append(
        {
          "segment_id": seg_id,
          "prim_path": prim_path,
          "source_ref": source_ref,
          "start": list(p_start),
          "end": list(p_end),
          "length_m": round(length, 6),
          "elevation_delta_m": round(p_end[2] - p_start[2], 6),
          "bend_angle_deg": round(bend_angle, 2),
          "bends": bends,
          "k_factor": round(k_bend, 4),
          "diameter_m": None,
        }
      )
      if length > 1e-12:
        prev_dir = vec
  else:
    open_gaps.append(f"{net_id}: route requires at least 2 waypoints or 1 explicit segment")

  return out_segments, len(open_gaps) == 0, open_gaps


def _evaluate_budget_checks(
  *,
  lumped: dict[str, dict[str, Any]],
  budget_decl: dict[str, dict[str, Any]],
  budget_ptr_base: str | None,
  inst_name: str,
  inst_data: dict[str, Any],
  components: dict[str, dict[str, Any]],
  root_name: str,
  rel_sdl: str,
) -> list[dict[str, Any]]:
  checks: list[dict[str, Any]] = []
  checked_params: set[str] = set()

  # 1. Explicit geometry_budget constraints
  for param_name, bounds in sorted(budget_decl.items()):
    if param_name not in lumped:
      continue
    actual = float(lumped[param_name]["value"])
    unit = str(lumped[param_name]["unit"])
    b_min = bounds.get("min")
    b_max = bounds.get("max")
    status = "pass"
    ratio_pct: float | None = None
    if isinstance(b_max, (int, float)) and b_max > 0:
      ratio_pct = round(100.0 * actual / float(b_max), 2)
      if actual > float(b_max) + 1e-9:
        status = "fail"
    if isinstance(b_min, (int, float)) and actual < float(b_min) - 1e-9:
      status = "fail"
    ptr = f"{budget_ptr_base}/{param_name}" if budget_ptr_base else None
    checks.append(
      {
        "parameter": param_name,
        "unit": unit,
        "actual": round(actual, 6),
        "budget_min": float(b_min) if isinstance(b_min, (int, float)) else None,
        "budget_max": float(b_max) if isinstance(b_max, (int, float)) else None,
        "budget_ratio_pct": ratio_pct,
        "status": status,
        "source_file": rel_sdl,
        "source_pointer": ptr,
        "basis": "explicit-geometry-budget",
      }
    )
    checked_params.add(param_name)

  # 2. Implicit comparison against assumed SDL behavior parameters (length_m, minor_loss_coefficient)
  for param_name in ("length_m", "minor_loss_coefficient"):
    if param_name in checked_params or param_name not in lumped:
      continue
    sdl_val, sdl_unit, sdl_state, sdl_ptr = _resolve_sdl_param(inst_name, inst_data, components, root_name, param_name)
    if sdl_val is None or sdl_val <= 0:
      continue
    actual = float(lumped[param_name]["value"])
    limit_max = sdl_val * (1.0 + _NOMINAL_BUDGET_TOLERANCE)
    ratio_pct = round(100.0 * actual / sdl_val, 2)
    status = "fail" if actual > limit_max + 1e-9 else "pass"
    checks.append(
      {
        "parameter": param_name,
        "unit": sdl_unit or lumped[param_name]["unit"],
        "actual": round(actual, 6),
        "assumed_nominal": round(sdl_val, 6),
        "budget_min": None,
        "budget_max": round(limit_max, 6),
        "budget_ratio_pct": ratio_pct,
        "status": status,
        "source_file": rel_sdl,
        "source_pointer": sdl_ptr,
        "basis": f"sdl-{sdl_state or 'assumed'}-nominal(+15%)",
      }
    )
  return checks


def extract_pex(
  path: Path,
  *,
  routing_file: str | None = None,
  discipline: str | None = None,
) -> PexExtractionResult:
  """Run LVS alignment and parasitic extraction from routing geometry against SDL."""
  root = path.expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError(f"Project is not initialized: {root}")

  sdl_path = root / project.source / "system.sdl.json"
  if not sdl_path.is_file():
    raise ProjectError(f"SDL source not found: {sdl_path.relative_to(root).as_posix()}")
  rel_sdl = sdl_path.relative_to(root).as_posix()
  sdl = _load_json(sdl_path.read_text(encoding="utf-8"))
  sdl_digest = file_digest(sdl_path)
  root_name, components, instances = _sdl_instance_info(sdl)

  routing_files = _discover_routing_files(root, project.source, routing_file=routing_file)
  if not routing_files:
    raise ProjectError("No routing source files with a `routes` array found in project source directory.")

  # Group routes by discipline
  grouped_routes: dict[str, list[tuple[Path, int, dict[str, Any], str]]] = {}
  layout_digests: dict[str, str] = {}
  for rfile in routing_files:
    rel_rfile = rfile.relative_to(root).as_posix()
    layout_digests[rel_rfile] = file_digest(rfile)
    doc = _load_json(rfile.read_text(encoding="utf-8"))
    default_disc = str(doc.get("discipline") or discipline or "hvac")
    fidelity = str(doc.get("fidelity") or "concept")
    for idx, route in enumerate(doc.get("routes", [])):
      if not isinstance(route, dict):
        continue
      disc = str(route.get("discipline") or default_disc).lower()
      if discipline and disc != discipline.lower():
        continue
      grouped_routes.setdefault(disc, []).append((rfile, idx, route, fidelity))

  if not grouped_routes:
    raise ProjectError(f"No routes matched discipline={discipline!r}.")

  # Identify all routable SDL instances for unrouted LVS check
  routable_instances = {
    name
    for name, data in instances.items()
    if isinstance(data, dict) and _is_routable_sdl_instance(name, data, components)
  }
  matched_instances: set[str] = set()
  for _disc_entries in grouped_routes.values():
    for _, _r_idx, _rt, _ in _disc_entries:
      _net_id = str(_rt.get("net_id") or _rt.get("id") or f"route-{_r_idx}")
      _target_inst = str(_rt.get("target") or _rt.get("instance") or _net_id)
      _short_inst = _target_inst.split(".", 1)[1] if _target_inst.startswith(f"{root_name}.") else _target_inst
      if _short_inst in instances:
        matched_instances.add(_short_inst)

  pex_dir = root / project.build / "pex"
  pex_dir.mkdir(parents=True, exist_ok=True)
  written_paths: list[Path] = []
  payloads: list[dict[str, Any]] = []
  overall_failed = False

  for disc, entries in sorted(grouped_routes.items()):
    nets: dict[str, dict[str, Any]] = {}
    lvs_summary = {"matched": [], "unrouted": [], "open": [], "orphan": []}
    fidelities: set[str] = set()

    for rfile, route_idx, route, fidelity in entries:
      fidelities.add(fidelity)
      rel_rfile = rfile.relative_to(root).as_posix()
      net_id = str(route.get("net_id") or route.get("id") or f"{disc}-route-{route_idx}")
      target_inst = str(route.get("target") or route.get("instance") or net_id)
      # Allow either "PIPE-CHW-01" or "ColdStation.PIPE-CHW-01"
      short_inst = target_inst.split(".", 1)[1] if target_inst.startswith(f"{root_name}.") else target_inst
      full_identity = f"{root_name}.{short_inst}"

      segments, is_continuous, open_gaps = _extract_segments_from_route(route, route_idx, rel_rfile)
      route_source_ref = f"{rel_rfile}#/routes/{route_idx}"

      if short_inst not in instances:
        lvs_status = "orphan"
        lvs_summary["orphan"].append(net_id)
        overall_failed = True
        inst_data: dict[str, Any] = {}
      elif not is_continuous:
        lvs_status = "open"
        lvs_summary["open"].append(net_id)
        matched_instances.add(short_inst)
        overall_failed = True
        inst_data = instances[short_inst]
      else:
        lvs_status = "matched"
        lvs_summary["matched"].append(net_id)
        matched_instances.add(short_inst)
        inst_data = instances[short_inst]

      total_length = round(sum(s["length_m"] for s in segments), 6)
      total_bends = sum(s["bends"] for s in segments)
      base_fittings_k = float(route.get("fittings_k", 0.0)) if isinstance(route.get("fittings_k"), (int, float)) else 0.0
      total_k = round(sum(s["k_factor"] for s in segments) + base_fittings_k, 4)
      elev_delta = round(sum(s["elevation_delta_m"] for s in segments), 6)
      all_z = [s["start"][2] for s in segments] + [s["end"][2] for s in segments]
      elev_rise = round(max(all_z) - min(all_z), 6) if all_z else 0.0

      lumped: dict[str, dict[str, Any]] = {
        "length_m": {"value": total_length, "unit": "m", "precision": 0.01},
        "bend_count": {"value": float(total_bends), "unit": "1", "precision": 1.0},
        "elevation_change_m": {"value": elev_delta, "unit": "m", "precision": 0.01},
        "elevation_rise_m": {"value": elev_rise, "unit": "m", "precision": 0.01},
      }

      if disc in _DISCIPLINE_HYDRAULIC:
        sdl_diam, _, _, _ = _resolve_sdl_param(short_inst, inst_data, components, root_name, "diameter_m") if inst_data else (None, None, None, None)
        route_diam = float(route["diameter_m"]) if isinstance(route.get("diameter_m"), (int, float)) else sdl_diam
        lumped["minor_loss_coefficient"] = {"value": total_k, "unit": "1", "precision": 0.05}
        if route_diam and route_diam > 0:
          total_vol = 0.0
          for seg in segments:
            d = seg["diameter_m"] or route_diam
            seg_vol = math.pi * (d ** 2) * seg["length_m"] / 4.0
            seg["diameter_m"] = d
            seg["water_volume_m3"] = round(seg_vol, 6)
            total_vol += seg_vol
          lumped["water_volume_m3"] = {"value": round(total_vol, 6), "unit": "m3", "precision": 1e-4}
        # Scale heat_loss_ua_w_k and wall_capacity_j_k proportionally if declared in SDL
        if inst_data:
          sdl_len, _, _, _ = _resolve_sdl_param(short_inst, inst_data, components, root_name, "length_m")
          if sdl_len and sdl_len > 0 and total_length > 0:
            scale = total_length / sdl_len
            for scaled_param, default_unit in (("heat_loss_ua_w_k", "W/K"), ("wall_capacity_j_k", "J/K")):
              base_val, base_unit, _, _ = _resolve_sdl_param(short_inst, inst_data, components, root_name, scaled_param)
              if base_val is not None:
                lumped[scaled_param] = {
                  "value": round(base_val * scale, 4),
                  "unit": base_unit or default_unit,
                  "precision": 0.01,
                }
      elif disc in _DISCIPLINE_ELECTRICAL:
        material = str(route.get("conductor", "copper")).lower()
        rho = _DEFAULT_AL_RESISTIVITY_OHM_M if material in {"al", "aluminum", "aluminium"} else _DEFAULT_CU_RESISTIVITY_OHM_M
        area_mm2 = float(route.get("area_mm2", 25.0))
        r_ohm = rho * total_length / (area_mm2 * 1e-6)
        x_ohm = float(route.get("reactance_ohm_per_m", _DEFAULT_REACTANCE_OHM_PER_M)) * total_length
        lumped["resistance_ohm"] = {"value": round(r_ohm, 6), "unit": "ohm", "precision": 1e-5}
        lumped["reactance_ohm"] = {"value": round(x_ohm, 6), "unit": "ohm", "precision": 1e-5}
        if isinstance(route.get("current_a"), (int, float)) and isinstance(route.get("voltage_v"), (int, float)) and route["voltage_v"] > 0:
          phases = int(route.get("phases", 3))
          pf = float(route.get("power_factor", 0.9))
          sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))
          factor = math.sqrt(3.0) if phases == 3 else 2.0
          dv = factor * float(route["current_a"]) * (r_ohm * pf + x_ohm * sin_phi)
          dv_pct = 100.0 * dv / float(route["voltage_v"])
          lumped["voltage_drop_v"] = {"value": round(dv, 4), "unit": "V", "precision": 0.01}
          lumped["voltage_drop_pct"] = {"value": round(dv_pct, 3), "unit": "%", "precision": 0.01}
      elif disc in _DISCIPLINE_OPTICAL:
        atten_db_km = float(route.get("attenuation_db_per_km", _DEFAULT_FIBER_ATTENUATION_DB_PER_KM))
        connectors = int(route.get("connectors", 2))
        splices = int(route.get("splices", 0))
        loss_db = (total_length / 1000.0) * atten_db_km + connectors * _DEFAULT_CONNECTOR_LOSS_DB + splices * _DEFAULT_SPLICE_LOSS_DB
        lumped["optical_loss_db"] = {"value": round(loss_db, 4), "unit": "dB", "precision": 0.01}
        lumped["propagation_delay_ns"] = {"value": round(total_length * 5.0, 2), "unit": "ns", "precision": 0.1}

      budget_checks: list[dict[str, Any]] = []
      if inst_data:
        budget_decl, budget_ptr_base = _resolve_geometry_budget(short_inst, inst_data, components, root_name)
        budget_checks = _evaluate_budget_checks(
          lumped=lumped,
          budget_decl=budget_decl,
          budget_ptr_base=budget_ptr_base,
          inst_name=short_inst,
          inst_data=inst_data,
          components=components,
          root_name=root_name,
          rel_sdl=rel_sdl,
        )
        if any(c["status"] == "fail" for c in budget_checks):
          overall_failed = True

      nets[net_id] = {
        "net_id": net_id,
        "target_instance": short_inst,
        "entity_id": full_identity,
        "sdl_ref": f"{rel_sdl}#/components/{root_name}/instances/{short_inst}" if short_inst in instances else None,
        "route_ref": route_source_ref,
        "prim_path": str(route.get("prim_path") or f"/World/PEX/{net_id}"),
        "lvs_status": lvs_status,
        "open_gaps": open_gaps,
        "lumped": lumped,
        "budget_checks": budget_checks,
        "segments": segments,
      }

    # Check unrouted SDL instances (attach to first/primary discipline)
    unrouted = sorted(routable_instances - matched_instances)
    if unrouted and disc == sorted(grouped_routes)[0]:
      lvs_summary["unrouted"] = unrouted
      overall_failed = True

    payload: dict[str, Any] = {
      "schema_version": PEX_SCHEMA_VERSION,
      "discipline": disc,
      "root": root_name,
      "status": "fail" if (lvs_summary["open"] or lvs_summary["orphan"] or lvs_summary["unrouted"] or any(
        c["status"] == "fail" for n in nets.values() for c in n["budget_checks"]
      )) else "pass",
      "provenance": {
        "sdl_file": rel_sdl,
        "sdl_digest": sdl_digest,
        "layout_files": [{"path": p, "digest": d} for p, d in sorted(layout_digests.items())],
        "extractor": f"texsys:pex-{disc}/1.0.0",
        "fidelity": sorted(fidelities)[0] if len(fidelities) == 1 else "mixed",
        "created_at": _utc_now(),
      },
      "lvs": lvs_summary,
      "nets": nets,
    }
    payload["digest"] = canonical_digest({k: v for k, v in payload.items() if k != "digest"})

    out_path = pex_dir / f"{disc}.pex.json"
    write_json(out_path, payload)
    written_paths.append(out_path)
    payloads.append(payload)

  index_path = pex_dir / "index.json"
  index_payload = {
    "schema_version": PEX_SCHEMA_VERSION,
    "status": "fail" if overall_failed else "pass",
    "sdl_digest": sdl_digest,
    "artifacts": [
      {
        "discipline": p["discipline"],
        "path": wp.relative_to(root).as_posix(),
        "status": p["status"],
        "digest": p["digest"],
      }
      for wp, p in zip(written_paths, payloads)
    ],
  }
  write_json(index_path, index_payload)
  return PexExtractionResult(
    status="fail" if overall_failed else "pass",
    artifacts=tuple(written_paths),
    index_path=index_path,
    payloads=tuple(payloads),
  )


def load_pex_artifacts(root: Path) -> list[tuple[Path, dict[str, Any]]]:
  """Load all valid build/pex/*.pex.json files in a project."""
  root = root.expanduser().resolve()
  try:
    project = inspect_project(root)
  except ProjectError:
    return []
  if project is None:
    return []
  pex_dir = root / project.build / "pex"
  if not pex_dir.is_dir():
    return []
  results: list[tuple[Path, dict[str, Any]]] = []
  for candidate in sorted(pex_dir.glob("*.pex.json")):
    if not candidate.is_file():
      continue
    try:
      data = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, ValueError):
      continue
    if isinstance(data, dict) and data.get("schema_version") == PEX_SCHEMA_VERSION:
      results.append((candidate, data))
  return results


def resolve_pex_parameter_overrides(
  root: Path,
  *,
  mode: str = "auto",
) -> tuple[dict[str, dict[str, dict[str, Any]]], list[tuple[str, str]]]:
  """Resolve non-destructive PEX parameter overrides keyed by SDL entity_id.

  mode:
    - "pre-layout": ignore PEX artifacts, use SDL budgets only.
    - "post-layout": require at least one PEX artifact and apply its overrides.
    - "auto": apply PEX overrides if build/pex/*.pex.json exists, otherwise pre-layout.
  """
  if mode == "pre-layout":
    return {}, []
  artifacts = load_pex_artifacts(root)
  if not artifacts:
    if mode == "post-layout":
      raise ProjectError("Post-layout simulation requires PEX artifacts; run `texsys pex extract` first.")
    return {}, []

  overrides: dict[str, dict[str, dict[str, Any]]] = {}
  digests: list[tuple[str, str]] = []
  root_resolved = root.expanduser().resolve()

  for path, payload in artifacts:
    rel_path = path.relative_to(root_resolved).as_posix()
    digests.append((rel_path, file_digest(path)))
    fidelity = str(payload.get("provenance", {}).get("fidelity", "concept"))
    extractor = str(payload.get("provenance", {}).get("extractor", "texsys:pex"))
    for net in payload.get("nets", {}).values():
      if not isinstance(net, dict) or net.get("lvs_status") == "orphan":
        continue
      entity_id = str(net.get("entity_id", ""))
      if not entity_id:
        continue
      prim_paths = [str(s.get("prim_path")) for s in net.get("segments", []) if s.get("prim_path")]
      if not prim_paths and net.get("prim_path"):
        prim_paths = [str(net["prim_path"])]
      budget_by_param = {
        str(c["parameter"]): c
        for c in net.get("budget_checks", [])
        if isinstance(c, dict) and c.get("parameter")
      }
      entity_map = overrides.setdefault(entity_id, {})
      for param_name, qty in net.get("lumped", {}).items():
        if not isinstance(qty, dict) or not isinstance(qty.get("value"), (int, float)):
          continue
        bcheck = budget_by_param.get(param_name)
        entity_map[param_name] = {
          "value": float(qty["value"]),
          "unit": str(qty.get("unit", "1")),
          "source": f"PEX 反注 ({extractor}, fidelity={fidelity}, ref={net.get('route_ref', rel_path)})",
          "pex_file": rel_path,
          "net_id": net.get("net_id"),
          "route_ref": net.get("route_ref"),
          "prim_paths": prim_paths,
          "fidelity": fidelity,
          "budget_check": bcheck,
          "segments": net.get("segments", []),
        }
  return overrides, digests
