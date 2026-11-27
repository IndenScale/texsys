"""Declarative zero-code ingestion adapters (IFC4, DXF, CSV/JSON inventory) into AIDC Design IR."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest


def ingest_ifc_to_design_ir(
  ifc_path: Path | str,
  mapping_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Extract site envelope, structural obstacles, placements, and pipe segments from IFC4 via IfcOpenShell."""
  import ifcopenshell

  path = Path(ifc_path)
  if not path.is_file():
    raise FileNotFoundError(f"IFC file not found: {path}")

  cfg = dict(mapping_config or {})
  model = ifcopenshell.open(str(path))
  obstacles: list[dict[str, Any]] = []
  placements: list[dict[str, Any]] = []
  pipe_segments: list[dict[str, Any]] = []

  def _placement_origin(entity: Any) -> list[float]:
    pl = getattr(entity, "ObjectPlacement", None)
    x, y, z = 0.0, 0.0, 0.0
    while pl is not None:
      rel = getattr(pl, "RelativePlacement", None)
      loc = getattr(rel, "Location", None) if rel is not None else None
      coords = getattr(loc, "Coordinates", None) if loc is not None else None
      if coords:
        x += float(coords[0]) if len(coords) > 0 else 0.0
        y += float(coords[1]) if len(coords) > 1 else 0.0
        z += float(coords[2]) if len(coords) > 2 else 0.0
      pl = getattr(pl, "PlacementRelTo", None)
    return [round(x, 4), round(y, 4), round(z, 4)]

  def _bbox_size(entity: Any, default: list[float]) -> list[float]:
    rep = getattr(entity, "Representation", None)
    if rep is None:
      return default
    for r in getattr(rep, "Representations", ()) or ():
      for item in getattr(r, "Items", ()) or ():
        if item.is_a("IfcExtrudedAreaSolid"):
          depth = float(getattr(item, "Depth", default[2]) or default[2])
          prof = getattr(item, "SweptArea", None)
          if prof and prof.is_a("IfcRectangleProfileDef"):
            xdim = float(getattr(prof, "XDim", default[0]) or default[0])
            ydim = float(getattr(prof, "YDim", default[1]) or default[1])
            return [round(xdim, 4), round(ydim, 4), round(depth, 4)]
          if prof and prof.is_a("IfcCircleProfileDef"):
            r_m = float(getattr(prof, "Radius", 0.1) or 0.1)
            return [round(2.0 * r_m, 4), round(2.0 * r_m, 4), round(depth, 4)]
    return default

  for col in model.by_type("IfcColumn"):
    origin = _placement_origin(col)
    size = _bbox_size(col, [0.6, 0.6, 4.5])
    obstacles.append({
      "id": str(getattr(col, "Name", None) or col.GlobalId),
      "kind": "column",
      "origin_m": origin,
      "size_m": size,
      "ifc_global_id": col.GlobalId,
    })

  for wall in model.by_type("IfcWall"):
    origin = _placement_origin(wall)
    size = _bbox_size(wall, [0.25, 4.0, 4.5])
    obstacles.append({
      "id": str(getattr(wall, "Name", None) or wall.GlobalId),
      "kind": "wall",
      "origin_m": origin,
      "size_m": size,
      "ifc_global_id": wall.GlobalId,
    })

  rack_prefixes = tuple(cfg.get("rack_name_prefixes") or ("RACK", "RK", "CAB", "NVL", "GB300"))
  cdu_prefixes = tuple(cfg.get("cdu_name_prefixes") or ("CDU", "XDU"))
  for eq in list(model.by_type("IfcElectricDistributionBoard")) + list(model.by_type("IfcUnitaryEquipment")) + list(model.by_type("IfcBuildingElementProxy")):
    name = str(getattr(eq, "Name", None) or eq.GlobalId)
    upper = name.upper()
    category = "cdu" if any(upper.startswith(p) for p in cdu_prefixes) else ("rack" if any(upper.startswith(p) for p in rack_prefixes) else "equipment")
    origin = _placement_origin(eq)
    default_sz = [0.9, 1.24, 2.07] if category == "cdu" else [0.6, 1.2, 2.4]
    size = _bbox_size(eq, default_sz)
    placements.append({
      "id": name,
      "category": category,
      "origin_m": origin,
      "size_m": size,
      "ifc_global_id": eq.GlobalId,
    })

  for pipe in model.by_type("IfcPipeSegment"):
    name = str(getattr(pipe, "Name", None) or pipe.GlobalId)
    origin = _placement_origin(pipe)
    size = _bbox_size(pipe, [0.2, 0.2, 5.0])
    radius = max(0.02, 0.5 * min(size[0], size[1]))
    pipe_segments.append({
      "id": name,
      "category": "pipe",
      "p0_m": origin,
      "p1_m": [origin[0], origin[1], round(origin[2] + size[2], 4)],
      "outer_radius_m": round(radius, 4),
      "ifc_global_id": pipe.GlobalId,
    })

  payload = {
    "schema_version": 1,
    "kind": "ingested-aidc-design-ir",
    "source_format": "ifc4",
    "source_file": path.name,
    "obstacles": obstacles,
    "placements": placements,
    "pipe_segments_3d": pipe_segments,
  }
  payload["source_digest"] = canonical_digest(payload)
  return payload


def ingest_dxf_to_design_ir(
  dxf_path: Path | str,
  layer_mapping: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Extract hall boundary, columns, racks, and pipe polylines from DXF via declarative layer mapping."""
  import ezdxf

  path = Path(dxf_path)
  if not path.is_file():
    raise FileNotFoundError(f"DXF file not found: {path}")

  cfg = dict(layer_mapping or {})
  col_layer = str(cfg.get("column_layer", "COLUMNS"))
  rack_layer = str(cfg.get("rack_layer", "RACKS"))
  pipe_layer = str(cfg.get("pipe_layer", "TCS_PIPING"))
  boundary_layer = str(cfg.get("boundary_layer", "HALL_BOUNDARY"))
  pipe_z_m = float(cfg.get("pipe_elevation_m", 3.2))
  pipe_radius_m = float(cfg.get("pipe_radius_m", 0.1))

  doc = ezdxf.readfile(str(path))
  msp = doc.modelspace()

  obstacles: list[dict[str, Any]] = []
  placements: list[dict[str, Any]] = []
  pipe_segments: list[dict[str, Any]] = []
  hall_bounds: dict[str, float] | None = None

  def _poly_bbox(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)

  for idx, ent in enumerate(msp):
    layer = str(ent.dxf.layer)
    handle = str(ent.dxf.handle)
    if ent.dxftype() in {"LWPOLYLINE", "POLYLINE"}:
      pts = [(float(p[0]), float(p[1])) for p in ent.get_points("xy")] if ent.dxftype() == "LWPOLYLINE" else [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in ent.vertices]
      if len(pts) < 2:
        continue
      if layer == boundary_layer:
        x0, y0, w, d = _poly_bbox(pts)
        hall_bounds = {"origin_x_m": round(x0, 4), "origin_y_m": round(y0, 4), "length_m": round(w, 4), "width_m": round(d, 4)}
      elif layer == col_layer:
        x0, y0, w, d = _poly_bbox(pts)
        obstacles.append({
          "id": f"COL-{handle}",
          "kind": "column",
          "origin_m": [round(x0, 4), round(y0, 4), 0.0],
          "size_m": [round(max(0.1, w), 4), round(max(0.1, d), 4), 4.5],
          "dxf_handle": handle,
        })
      elif layer == rack_layer:
        x0, y0, w, d = _poly_bbox(pts)
        placements.append({
          "id": f"RACK-{handle}",
          "category": "rack",
          "origin_m": [round(x0, 4), round(y0, 4), 0.0],
          "size_m": [round(max(0.3, w), 4), round(max(0.3, d), 4), 2.4],
          "dxf_handle": handle,
        })
      elif layer == pipe_layer:
        for seg_i in range(len(pts) - 1):
          p0, p1 = pts[seg_i], pts[seg_i + 1]
          pipe_segments.append({
            "id": f"PIPE-{handle}-{seg_i}",
            "category": "pipe",
            "p0_m": [round(p0[0], 4), round(p0[1], 4), pipe_z_m],
            "p1_m": [round(p1[0], 4), round(p1[1], 4), pipe_z_m],
            "outer_radius_m": pipe_radius_m,
            "dxf_handle": handle,
          })
    elif ent.dxftype() == "LINE" and layer == pipe_layer:
      st, ed = ent.dxf.start, ent.dxf.end
      pipe_segments.append({
        "id": f"PIPE-{handle}",
        "category": "pipe",
        "p0_m": [round(float(st.x), 4), round(float(st.y), 4), round(float(st.z) or pipe_z_m, 4)],
        "p1_m": [round(float(ed.x), 4), round(float(ed.y), 4), round(float(ed.z) or pipe_z_m, 4)],
        "outer_radius_m": pipe_radius_m,
        "dxf_handle": handle,
      })

  payload = {
    "schema_version": 1,
    "kind": "ingested-aidc-design-ir",
    "source_format": "dxf",
    "source_file": path.name,
    "hall_bounds": hall_bounds,
    "obstacles": obstacles,
    "placements": placements,
    "pipe_segments_3d": pipe_segments,
  }
  payload["source_digest"] = canonical_digest(payload)
  return payload


def ingest_tabular_inventory(
  table_path: Path | str,
  mapping_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Ingest CSV or JSON equipment inventory using a declarative column mapping spec (zero custom Python)."""
  path = Path(table_path)
  if not path.is_file():
    raise FileNotFoundError(f"Tabular inventory file not found: {path}")

  cfg = dict(mapping_spec or {})
  col_map = dict(cfg.get("columns") or {
    "id": "id",
    "power_kw": "power_kw",
    "liquid_cooling_fraction": "liquid_cooling_fraction",
    "coupler_family": "coupler_family",
    "branch_count": "branch_count",
  })

  rows: list[dict[str, Any]] = []
  if path.suffix.lower() == ".json":
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw if isinstance(raw, list) else list(raw.get("rows") or [])
  else:
    with path.open("r", encoding="utf-8", newline="") as handle:
      reader = csv.DictReader(handle)
      rows = list(reader)

  racks: list[dict[str, Any]] = []
  for idx, row in enumerate(rows):
    rid = str(row.get(col_map.get("id", "id")) or f"RACK-{idx + 1:03d}")
    p_kw = float(row.get(col_map.get("power_kw", "power_kw"), 120.0))
    liq_frac = float(row.get(col_map.get("liquid_cooling_fraction", "liquid_cooling_fraction"), 0.90))
    coupler = str(row.get(col_map.get("coupler_family", "coupler_family"), "orv3-bmqc"))
    branches = int(float(row.get(col_map.get("branch_count", "branch_count"), 18)))
    racks.append({
      "id": rid,
      "power_kw": p_kw,
      "liquid_cooling_fraction": liq_frac,
      "coupler_family": coupler,
      "branch_count": branches,
    })

  payload = {
    "schema_version": 1,
    "kind": "ingested-aidc-tabular-racks",
    "source_file": path.name,
    "racks": racks,
    "total_it_kw": round(sum(r["power_kw"] for r in racks), 3),
  }
  payload["source_digest"] = canonical_digest(payload)
  return payload
