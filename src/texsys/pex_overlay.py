"""CAE Post-Processing Field Overlay generation and PEX 3D scene projection.

Produces lightweight, declarative scalar/time-series field overlays keyed by USD
`prim_path` (for 3D ScenePreview) and SDL `entity_id` (for 2D schematic views),
keeping authoritative geometry layers pure and simulation-independent.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, write_json
from texsys.pex import load_pex_artifacts
from texsys.project import ProjectError, inspect_project

OVERLAY_SCHEMA_VERSION = 1


def _utc_now() -> str:
  return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_float(value: Any) -> float | None:
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    return None
  f = float(value)
  return f if math.isfinite(f) else None


def _downsample_indices(total: int, max_points: int = 60) -> list[int]:
  if total <= max_points:
    return list(range(total))
  step = (total - 1) / (max_points - 1)
  return sorted({min(total - 1, int(round(i * step))) for i in range(max_points)})


def build_field_overlay(
  root: Path,
  *,
  simulation_report: dict[str, Any] | None = None,
  run_id: str | None = None,
  mode: str = "post-layout",
) -> tuple[Path, dict[str, Any]]:
  """Build a canonical CAE field overlay from PEX artifacts and optional simulation report."""
  root = root.expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError(f"Project is not initialized: {root}")

  pex_artifacts = load_pex_artifacts(root)
  fields: dict[str, dict[str, Any]] = {}
  bindings: dict[str, dict[str, Any]] = {}
  schematic_bindings: dict[str, dict[str, Any]] = {}
  timestamps_s: list[float] = []

  sim_vars: dict[str, list[float]] = {}
  sim_indices: list[int] = []
  if isinstance(simulation_report, dict):
    raw_times = simulation_report.get("times_s") or simulation_report.get("time_s") or []
    if isinstance(raw_times, list) and raw_times:
      sim_indices = _downsample_indices(len(raw_times), max_points=60)
      timestamps_s = [round(float(raw_times[i]), 3) for i in sim_indices]
    raw_vars = simulation_report.get("variables")
    if isinstance(raw_vars, dict):
      for key, entry in raw_vars.items():
        series = entry.get("values") if isinstance(entry, dict) else entry
        if isinstance(series, list) and series:
          if sim_indices:
            sim_vars[key] = [round(float(series[i]), 4) for i in sim_indices if i < len(series)]
          else:
            sim_vars[key] = [round(float(v), 4) for v in series if _safe_float(v) is not None]

  # Track dynamic ranges for each field
  field_values: dict[str, list[float]] = {}

  def _record(field_id: str, val: float | list[float]) -> None:
    bucket = field_values.setdefault(field_id, [])
    if isinstance(val, list):
      bucket.extend(v for v in val if math.isfinite(v))
    elif math.isfinite(val):
      bucket.append(val)

  # 1. Populate from PEX segments & lumped results
  for pex_path, payload in pex_artifacts:
    rel_pex = pex_path.relative_to(root).as_posix()
    for net in payload.get("nets", {}).values():
      if not isinstance(net, dict):
        continue
      entity_id = str(net.get("entity_id", ""))
      lumped = net.get("lumped", {})
      segments = net.get("segments", [])
      total_len = max(1e-9, float(lumped.get("length_m", {}).get("value", 0.0)))

      # Compute worst budget ratio for this net
      budget_ratio = 0.0
      budget_failed = False
      for check in net.get("budget_checks", []):
        if isinstance(check, dict):
          ratio = _safe_float(check.get("budget_ratio_pct"))
          if ratio is not None:
            budget_ratio = max(budget_ratio, ratio)
          if check.get("status") == "fail":
            budget_failed = True

      severity = "error" if (budget_failed or net.get("lvs_status") in {"open", "orphan"}) else "normal"

      # Look up simulation variables matching this entity_id
      inlet_temp = sim_vars.get(f"{entity_id}.inlet_temperature_c")
      outlet_temp = sim_vars.get(f"{entity_id}.outlet_temperature_c")
      dp_pa = sim_vars.get(f"{entity_id}.pressure_drop_pa")
      flow_m3_s = sim_vars.get(f"{entity_id}.flow_m3_s") or sim_vars.get(f"{entity_id}.volumetric_flow_m3_s")

      # 2D Schematic binding
      if entity_id:
        sch_entry: dict[str, Any] = {
          "entity_id": entity_id,
          "net_id": net.get("net_id"),
          "source_ref": net.get("sdl_ref"),
          "route_ref": net.get("route_ref"),
          "pex_file": rel_pex,
          "severity": severity,
          "values": {},
        }
        if budget_ratio > 0:
          sch_entry["values"]["budget_ratio_pct"] = round(budget_ratio, 2)
        if "length_m" in lumped:
          sch_entry["values"]["length_m"] = lumped["length_m"]["value"]
        if "voltage_drop_pct" in lumped:
          sch_entry["values"]["voltage_drop_pct"] = lumped["voltage_drop_pct"]["value"]
        if outlet_temp:
          sch_entry["values"]["temperature_c"] = outlet_temp
        if dp_pa:
          sch_entry["values"]["pressure_drop_kpa"] = [round(abs(v) / 1000.0, 3) for v in dp_pa]
        schematic_bindings[entity_id] = sch_entry

      # 3D Per-segment bindings
      cum_len = 0.0
      for seg in segments:
        if not isinstance(seg, dict) or not seg.get("prim_path"):
          continue
        prim_path = str(seg["prim_path"])
        seg_len = float(seg.get("length_m", 0.0))
        mid_frac = (cum_len + 0.5 * seg_len) / total_len
        cum_len += seg_len
        len_frac = seg_len / total_len

        seg_vals: dict[str, Any] = {}
        if budget_ratio > 0:
          seg_vals["budget_ratio_pct"] = round(budget_ratio, 2)
          _record("budget_ratio_pct", budget_ratio)
        if seg.get("k_factor") is not None:
          kf = float(seg["k_factor"])
          seg_vals["k_factor"] = round(kf, 3)
          _record("k_factor", kf)
        if "voltage_drop_pct" in lumped:
          vd = round(float(lumped["voltage_drop_pct"]["value"]) * mid_frac, 3)
          seg_vals["voltage_drop_pct"] = vd
          _record("voltage_drop_pct", vd)

        # Distribute simulation temperature and pressure drop physically along segments
        if inlet_temp and outlet_temp and len(inlet_temp) == len(outlet_temp):
          seg_temp = [round(ti + (to - ti) * mid_frac, 3) for ti, to in zip(inlet_temp, outlet_temp)]
          seg_vals["temperature_c"] = seg_temp
          _record("temperature_c", seg_temp)
        elif outlet_temp:
          seg_vals["temperature_c"] = outlet_temp
          _record("temperature_c", outlet_temp)

        if dp_pa:
          seg_dp = [round(abs(v) * len_frac / 1000.0, 3) for v in dp_pa]
          seg_vals["pressure_drop_kpa"] = seg_dp
          _record("pressure_drop_kpa", seg_dp)

        if flow_m3_s and seg.get("diameter_m") and float(seg["diameter_m"]) > 0:
          area = math.pi * (float(seg["diameter_m"]) ** 2) / 4.0
          seg_vel = [round(abs(q) / area, 3) for q in flow_m3_s]
          seg_vals["flow_velocity_m_s"] = seg_vel
          _record("flow_velocity_m_s", seg_vel)

        bindings[prim_path] = {
          "entity_id": entity_id,
          "segment_id": seg.get("segment_id"),
          "net_id": net.get("net_id"),
          "source_ref": net.get("sdl_ref"),
          "route_ref": seg.get("source_ref") or net.get("route_ref"),
          "severity": severity,
          "values": seg_vals,
        }

  # 2. Also bind equipment entities directly if simulation variables exist for them
  if isinstance(simulation_report, dict):
    assertions_by_var: dict[str, dict[str, Any]] = {}
    for item in simulation_report.get("assertions", []):
      if isinstance(item, dict) and item.get("variable"):
        assertions_by_var[str(item["variable"])] = item

    seen_eq: set[str] = set()
    for var_name in sim_vars:
      if "." not in var_name:
        continue
      entity_prefix = var_name.rsplit(".", 1)[0]
      if entity_prefix in seen_eq or entity_prefix in schematic_bindings:
        continue
      seen_eq.add(entity_prefix)
      temp_series = sim_vars.get(f"{entity_prefix}.outlet_temperature_c")
      if not temp_series:
        continue
      clean_name = entity_prefix.replace(".", "/").replace("#", "_")
      prim_path = f"/World/Equipment/{clean_name}"
      assertion = assertions_by_var.get(f"{entity_prefix}.outlet_temperature_c")
      sev = "error" if (assertion and assertion.get("status") == "fail") else "normal"
      _record("temperature_c", temp_series)
      bindings.setdefault(
        prim_path,
        {
          "entity_id": entity_prefix,
          "severity": sev,
          "values": {"temperature_c": temp_series},
        },
      )

  # 3. Build field metadata descriptors
  _FIELD_SPECS: dict[str, dict[str, Any]] = {
    "temperature_c": {
      "label": "介质温度",
      "unit": "°C",
      "colormap": "turbo",
      "limit_max": 12.0,
      "limit_min": 4.0,
    },
    "pressure_drop_kpa": {
      "label": "管段压降",
      "unit": "kPa",
      "colormap": "viridis",
      "limit_max": None,
      "limit_min": None,
    },
    "flow_velocity_m_s": {
      "label": "管内流速",
      "unit": "m/s",
      "colormap": "viridis",
      "limit_max": 3.0,
      "limit_min": None,
    },
    "budget_ratio_pct": {
      "label": "PEX 预算占用率",
      "unit": "%",
      "colormap": "rdylgn_r",
      "limit_max": 100.0,
      "limit_min": None,
    },
    "k_factor": {
      "label": "局部阻力系数 K",
      "unit": "1",
      "colormap": "turbo",
      "limit_max": None,
      "limit_min": None,
    },
    "voltage_drop_pct": {
      "label": "末端压降",
      "unit": "%",
      "colormap": "rdylgn_r",
      "limit_max": 5.0,
      "limit_min": None,
    },
  }

  for fid, vals in field_values.items():
    if not vals:
      continue
    spec = _FIELD_SPECS.get(fid, {"label": fid, "unit": "", "colormap": "viridis", "limit_max": None, "limit_min": None})
    lo, hi = min(vals), max(vals)
    if math.isclose(lo, hi):
      hi = lo + 1.0
    fields[fid] = {
      "id": fid,
      "label": spec["label"],
      "unit": spec["unit"],
      "colormap": spec["colormap"],
      "range": [round(lo, 4), round(hi, 4)],
      "limit_min": spec["limit_min"],
      "limit_max": spec["limit_max"],
      "transient": bool(timestamps_s and any(isinstance(b["values"].get(fid), list) for b in bindings.values())),
    }

  payload: dict[str, Any] = {
    "schema_version": OVERLAY_SCHEMA_VERSION,
    "run_id": run_id or f"pex-overlay-{_utc_now().replace(':', '')}",
    "mode": mode,
    "created_at": _utc_now(),
    "timestamps_s": timestamps_s,
    "fields": fields,
    "bindings": bindings,
    "schematic_bindings": schematic_bindings,
  }
  payload["digest"] = canonical_digest({k: v for k, v in payload.items() if k != "digest"})

  overlay_dir = root / project.build / "overlay"
  overlay_dir.mkdir(parents=True, exist_ok=True)
  latest_path = overlay_dir / "latest.overlay.json"
  write_json(latest_path, payload)
  return latest_path, payload


def generate_pex_scene_usda(root: Path, output_rel: str = "build/scenes/pex-routing.usda") -> Path:
  """Generate an ASCII OpenUSD (.usda) scene from PEX routed segments with matching prim_paths."""
  root = root.expanduser().resolve()
  artifacts = load_pex_artifacts(root)
  if not artifacts:
    raise ProjectError("No PEX artifacts found to generate 3D routing scene.")

  lines: list[str] = [
    "#usda 1.0",
    "(",
    '    defaultPrim = "World"',
    "    metersPerUnit = 1",
    '    upAxis = "Z"',
    ")",
    "",
    'def Xform "World"',
    "{",
  ]

  # Group segments by top-level prim parent so valid USDA hierarchy is produced
  tree: dict[str, Any] = {}
  for _, payload in artifacts:
    for net in payload.get("nets", {}).values():
      if not isinstance(net, dict):
        continue
      for seg in net.get("segments", []):
        if not isinstance(seg, dict) or not seg.get("prim_path"):
          continue
        parts = [p for p in str(seg["prim_path"]).strip("/").split("/") if p]
        if parts and parts[0] == "World":
          parts = parts[1:]
        if not parts:
          continue
        cursor = tree
        for part in parts[:-1]:
          cursor = cursor.setdefault(part, {})
        cursor[parts[-1]] = ("__SEGMENT__", seg, net.get("entity_id", ""))

  def _emit_segment_mesh(name: str, seg: dict[str, Any], entity_id: str, indent: str) -> list[str]:
    p0 = seg["start"]
    p1 = seg["end"]
    dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length <= 1e-6:
      return []
    diam = float(seg.get("diameter_m") or 0.12)
    half = max(0.04, diam * 0.5)
    # Trim both ends by (half + 5mm) so orthogonal pipe segments never clash at elbows
    trim = min(half + 0.005, length * 0.25)
    ux, uy, uz = dx / length, dy / length, dz / length
    s0 = (p0[0] + ux * trim, p0[1] + uy * trim, p0[2] + uz * trim)
    s1 = (p1[0] - ux * trim, p1[1] - uy * trim, p1[2] - uz * trim)
    # Pick a perpendicular vector
    if abs(uz) < 0.9:
      rx, ry, rz = -uy, ux, 0.0
    else:
      rx, ry, rz = 1.0, 0.0, 0.0
    rl = math.sqrt(rx * rx + ry * ry + rz * rz)
    rx, ry, rz = rx / rl, ry / rl, rz / rl
    vx, vy, vz = uy * rz - uz * ry, uz * rx - ux * rz, ux * ry - uy * rx

    pts: list[tuple[float, float, float]] = []
    for base in (s0, s1):
      for sr, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        pts.append((
          round(base[0] + half * (sr * rx + sv * vx), 5),
          round(base[1] + half * (sr * ry + sv * vy), 5),
          round(base[2] + half * (sr * rz + sv * vz), 5),
        ))
    pts_str = ", ".join(f"({x}, {y}, {z})" for x, y, z in pts)
    return [
      f'{indent}def Mesh "{name}"',
      f"{indent}{{",
      f"{indent}    int[] faceVertexCounts = [4, 4, 4, 4, 4, 4]",
      f"{indent}    int[] faceVertexIndices = [0, 3, 2, 1, 4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5, 2, 3, 7, 6, 3, 0, 4, 7]",
      f"{indent}    point3f[] points = [{pts_str}]",
      f'{indent}    color3f[] primvars:displayColor = [(0.24, 0.58, 0.78)]',
      f'{indent}    custom string texsys:entity_id = "{entity_id}"',
      f'{indent}    custom double texsys:length_m = {seg["length_m"]}',
      f"{indent}}}",
    ]

  def _emit_tree(node: dict[str, Any], indent: str) -> None:
    for key, val in sorted(node.items()):
      safe_key = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in key)
      if isinstance(val, tuple) and val[0] == "__SEGMENT__":
        lines.extend(_emit_segment_mesh(safe_key, val[1], val[2], indent))
      elif isinstance(val, dict):
        lines.append(f'{indent}def Xform "{safe_key}"')
        lines.append(f"{indent}{{")
        _emit_tree(val, indent + "    ")
        lines.append(f"{indent}}}")

  _emit_tree(tree, "    ")
  lines.append("}")
  lines.append("")

  out_path = root / output_rel
  out_path.parent.mkdir(parents=True, exist_ok=True)
  out_path.write_text("\n".join(lines), encoding="utf-8")
  return out_path
