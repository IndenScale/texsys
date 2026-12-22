"""TexSys Interactive SimReady & Simulation Heatmap Add-on for Blender (4.x / 5.x).

Provides a custom right-hand N-Panel ('TexSys') inside Blender's 3D Viewport allowing engineers to:
- Independently switch asset groups (External Shell / Internal Structure / MEP & IT Fit-Out)
  between Clay White-Model, Translucent Ghost Shell, Hero PBR Materials, and Hidden Cutaway.
- Load NGSolve / VTK XML (.vtu) binary appended simulation fields directly onto Blender meshes
  as live scientific-colormap heatmaps (Turbo colormap + adjustable min/max & emission strength).
- Inspect ConnectionPoints and apply one-click presentation presets (Mixed / Cutaway / Hero / Clay).

Usage (CLI launcher):
  blender --python tools/blender_texsys_addon.py -- --usd <scene.usda> [--vtu <fields.vtu>] [--preset mixed]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import struct
import sys
from typing import Any

import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

bl_info = {
  "name": "TexSys SimReady & Heatmap Viewer",
  "author": "TexSys",
  "version": (1, 0, 0),
  "blender": (4, 2, 0),
  "location": "View3D > Sidebar > TexSys",
  "description": "Mixed Clay / Hero PBR / Simulation VTU Heatmap controls for TexSys SimReady USD scenes",
  "category": "3D View",
}

GROUP_EXTERNAL = "TexSys_External_Shell"
GROUP_INTERNAL = "TexSys_Internal_Structure"
GROUP_FITOUT = "TexSys_Core_Equipment"
GROUP_HEATMAP = "TexSys_Simulation_Heatmap"
GROUP_PORTS = "TexSys_ConnectionPoints"

# Runtime cache for parsed VTU field arrays so slider updates run at 60fps
_VTU_CACHE: dict[str, dict[str, Any]] = {}
_IN_SITU_BINDINGS: dict[str, dict[str, Any]] = {}
_ORIGINAL_MATS: dict[str, list[Any]] = {}


def _turbo_rgb(t: float) -> tuple[float, float, float]:
  """Compact polynomial approximation of Google Turbo scientific colormap (t in [0, 1])."""
  x = min(1.0, max(0.0, float(t)))
  r = 0.13572138 + x * (4.61539260 + x * (-42.66032258 + x * (132.13108234 + x * (-152.94239396 + x * 59.28637943))))
  g = 0.09140261 + x * (2.19418839 + x * (4.84296658 + x * (-14.18503333 + x * (4.27729857 + x * 2.82956604))))
  b = 0.10667330 + x * (12.64194608 + x * (-60.58204836 + x * (110.36276771 + x * (-89.90310912 + x * 27.34824973))))
  return (min(1.0, max(0.0, r)), min(1.0, max(0.0, g)), min(1.0, max(0.0, b)))


def _parse_ngsolve_vtu(vtu_path: Path) -> dict[str, Any]:
  """Pure-stdlib parser for NGSolve XML UnstructuredGrid (.vtu) binary appended files."""
  raw = vtu_path.read_bytes()
  marker = b'<AppendedData encoding="raw">'
  pos = raw.find(marker)
  if pos < 0:
    raise ValueError(f"Unsupported VTU format (missing raw AppendedData): {vtu_path}")
  header_text = raw[:pos].decode("utf-8", errors="ignore")
  underscore = raw.find(b"_", pos + len(marker))
  if underscore < 0:
    raise ValueError(f"Malformed AppendedData section in {vtu_path}")
  bin_start = underscore + 1

  type_map = {"Float64": ("d", 8), "Float32": ("f", 4), "Int32": ("i", 4), "Int64": ("q", 8), "UInt8": ("B", 1)}

  def _read_array(name: str) -> tuple[list[Any], int]:
    pat = re.compile(rf'<DataArray[^>]*Name="{re.escape(name)}"[^>]*>', re.IGNORECASE)
    m = pat.search(header_text)
    if not m:
      raise KeyError(f"DataArray {name!r} not found in {vtu_path}")
    tag = m.group(0)
    dtype = re.search(r'type="([^"]+)"', tag).group(1)  # type: ignore[union-attr]
    offset = int(re.search(r'offset="(\d+)"', tag).group(1))  # type: ignore[union-attr]
    comp_m = re.search(r'NumberOfComponents="(\d+)"', tag)
    ncomp = int(comp_m.group(1)) if comp_m else 1
    fmt_char, item_sz = type_map[dtype]
    start = bin_start + offset
    nbytes = struct.unpack_from("<I", raw, start)[0]
    count = nbytes // item_sz
    vals = list(struct.unpack_from(f"<{count}{fmt_char}", raw, start + 4))
    return vals, ncomp

  pts_flat, _ = _read_array("Points")
  pts = [(pts_flat[i], pts_flat[i + 1], pts_flat[i + 2]) for i in range(0, len(pts_flat), 3)]
  conn, _ = _read_array("connectivity")
  offsets, _ = _read_array("offsets")
  cell_types: list[int] | None = None
  try:
    ct_vals, _ = _read_array("types")
    cell_types = [int(v) for v in ct_vals]
  except KeyError:
    cell_types = None

  faces: list[tuple[int, ...]] = []
  tet_face_counts: dict[tuple[int, int, int], tuple[int, tuple[int, int, int]]] = {}
  prev = 0
  for idx_c, off in enumerate(offsets):
    cell = conn[prev:off]
    prev = off
    ctype = cell_types[idx_c] if (cell_types is not None and idx_c < len(cell_types)) else None
    if ctype == 10 and len(cell) == 4:
      # VTK_TETRA (3D solid FEM): collect boundary faces (occurring once)
      a, b, c, d = int(cell[0]), int(cell[1]), int(cell[2]), int(cell[3])
      for tri in ((a, b, c), (a, b, d), (a, c, d), (b, c, d)):
        key = tuple(sorted(tri))
        cnt, orig = tet_face_counts.get(key, (0, tri))
        tet_face_counts[key] = (cnt + 1, orig)
    elif len(cell) in (3, 4):
      faces.append(tuple(int(v) for v in cell))
    elif len(cell) == 6:
      # Quadratic triangle (P2) -> corner nodes 0, 1, 2
      faces.append((int(cell[0]), int(cell[1]), int(cell[2])))

  if tet_face_counts:
    for cnt, orig in tet_face_counts.values():
      if cnt == 1:
        faces.append(orig)

  pd_m = re.search(r"<PointData>(.*?)</PointData>", header_text, re.DOTALL | re.IGNORECASE)
  fields: dict[str, list[float]] = {}
  if pd_m:
    for am in re.finditer(r'Name="([^"]+)"', pd_m.group(1)):
      fname = am.group(1)
      fvals, ncomp = _read_array(fname)
      if ncomp == 1:
        fields[fname] = [float(v) for v in fvals]

  return {"points": pts, "faces": faces, "fields": fields, "path": str(vtu_path)}


def _ensure_collection(name: str) -> bpy.types.Collection:
  col = bpy.data.collections.get(name)
  if col is None:
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)
  return col


def _move_to_collection(obj: bpy.types.Object, target: bpy.types.Collection) -> None:
  for col in list(obj.users_collection):
    col.objects.unlink(obj)
  target.objects.link(obj)


def _get_or_create_clay_material() -> bpy.types.Material:
  mat = bpy.data.materials.get("TexSys_Mat_Clay")
  if mat is not None:
    return mat
  mat = bpy.data.materials.new("TexSys_Mat_Clay")
  mat.use_nodes = True
  bsdf = mat.node_tree.nodes.get("Principled BSDF")
  if bsdf:
    bsdf.inputs["Base Color"].default_value = (0.86, 0.87, 0.90, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.0
    bsdf.inputs["Roughness"].default_value = 0.88
  return mat


def _get_or_create_ghost_material() -> bpy.types.Material:
  mat = bpy.data.materials.get("TexSys_Mat_GhostShell")
  if mat is not None:
    return mat
  mat = bpy.data.materials.new("TexSys_Mat_GhostShell")
  mat.use_nodes = True
  bsdf = mat.node_tree.nodes.get("Principled BSDF")
  if bsdf:
    bsdf.inputs["Base Color"].default_value = (0.84, 0.88, 0.94, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.05
    bsdf.inputs["Roughness"].default_value = 0.22
    bsdf.inputs["Alpha"].default_value = 0.14
  if hasattr(mat, "blend_method"):
    mat.blend_method = "BLEND"
  return mat


def _get_or_create_heatmap_material(emission_strength: float = 1.6) -> bpy.types.Material:
  mat = bpy.data.materials.get("TexSys_Mat_Heatmap")
  if mat is None:
    mat = bpy.data.materials.new("TexSys_Mat_Heatmap")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "TexSysHeatmap"
    nt.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    if "Emission Color" in bsdf.inputs:
      nt.links.new(attr.outputs["Color"], bsdf.inputs["Emission Color"])
      bsdf.inputs["Emission Strength"].default_value = emission_strength
    bsdf.inputs["Roughness"].default_value = 0.35
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
  else:
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf and "Emission Strength" in bsdf.inputs:
      bsdf.inputs["Emission Strength"].default_value = emission_strength
  return mat


def _apply_group_mode(col_name: str, mode: str) -> None:
  col = bpy.data.collections.get(col_name)
  if col is None:
    return
  clay = _get_or_create_clay_material()
  ghost = _get_or_create_ghost_material()
  for obj in col.objects:
    if obj.type != "MESH":
      continue
    if mode == "HIDDEN":
      obj.hide_viewport = True
      obj.hide_render = True
      continue
    obj.hide_viewport = False
    obj.hide_render = False
    if obj.name not in _ORIGINAL_MATS:
      _ORIGINAL_MATS[obj.name] = list(obj.data.materials)
    # Preserve in-situ heatmap material when active
    if obj.name in _IN_SITU_BINDINGS and getattr(bpy.context.scene.texsys_viewer, "show_heatmap", False):
      if getattr(bpy.context.scene.texsys_viewer, "mapping_mode", "IN_SITU") in {"IN_SITU", "BOTH"}:
        continue
    obj.data.materials.clear()
    if mode == "CLAY":
      obj.data.materials.append(clay)
    elif mode == "GHOST":
      obj.data.materials.append(ghost)
    else:  # HERO
      for m in _ORIGINAL_MATS.get(obj.name, []):
        obj.data.materials.append(m)


def _match_in_situ_targets(field_name: str, explicit_patterns: list[str] | None = None) -> list[bpy.types.Object]:
  """Select 3D scene entity meshes corresponding to a physical simulation field."""
  fname = field_name.lower()
  if explicit_patterns:
    patterns = [p.upper() for p in explicit_patterns]
  elif any(k in fname for k in ("von_mises", "stress", "disp", "strain")):
    patterns = ["ISO_CC_", "CORNER", "POST_"]
  elif any(k in fname for k in ("current", "j_mag", "em_", "joule", "bus")):
    patterns = ["BUSBAR", "BUSWAY", "FIT_SHAPED_BUSBAR"]
  elif any(k in fname for k in ("press", "dp_", "bar", "pa", "flow", "vel")):
    patterns = ["FWS_", "PIPE", "BUFFER_TANK", "FILTER"]
  else:
    patterns = ["FIT_RACK", "FIT_CDU", "FIT_FWS", "FIT_BUFFER_TANK", "BUSBAR", "RACK", "CDU"]

  matched: list[bpy.types.Object] = []
  for obj in bpy.data.objects:
    if obj.type != "MESH":
      continue
    if obj.name.startswith("TexSys_"):
      continue
    up = obj.name.upper()
    if any(pat in up for pat in patterns):
      matched.append(obj)
  return matched


def _bind_vtu_in_situ_to_meshes(
  parsed_vtu: dict[str, Any],
  *,
  field_name: str | None = None,
  target_patterns: list[str] | None = None,
) -> int:
  """Map VTU nodal scalar fields directly onto matching 3D entity mesh vertices via normalized KDTree."""
  fields = parsed_vtu.get("fields") or {}
  if not fields:
    return 0
  active_fname = field_name if (field_name and field_name in fields) else next(iter(fields))
  pts = parsed_vtu["points"]
  if not pts:
    return 0

  xs = [p[0] for p in pts]
  ys = [p[1] for p in pts]
  zs = [p[2] for p in pts]
  vmin_p = (min(xs), min(ys), min(zs))
  vspan_p = (max(max(xs) - vmin_p[0], 1e-6), max(max(ys) - vmin_p[1], 1e-6), max(max(zs) - vmin_p[2], 1e-6))

  kd = KDTree(len(pts))
  for i, (px, py, pz) in enumerate(pts):
    kd.insert(((px - vmin_p[0]) / vspan_p[0], (py - vmin_p[1]) / vspan_p[1], (pz - vmin_p[2]) / vspan_p[2]), i)
  kd.balance()

  targets = _match_in_situ_targets(active_fname, explicit_patterns=target_patterns)
  bound_count = 0
  for obj in targets:
    mesh = obj.data
    if not mesh.vertices:
      continue
    if obj.name not in _ORIGINAL_MATS:
      _ORIGINAL_MATS[obj.name] = list(mesh.materials)
    vcoords = [v.co for v in mesh.vertices]
    m_min = (min(v.x for v in vcoords), min(v.y for v in vcoords), min(v.z for v in vcoords))
    m_span = (
      max(max(v.x for v in vcoords) - m_min[0], 1e-6),
      max(max(v.y for v in vcoords) - m_min[1], 1e-6),
      max(max(v.z for v in vcoords) - m_min[2], 1e-6),
    )
    mapped_fields: dict[str, list[float]] = {fn: [] for fn in fields}
    for co in vcoords:
      nx = (co.x - m_min[0]) / m_span[0]
      ny = (co.y - m_min[1]) / m_span[1]
      nz = (co.z - m_min[2]) / m_span[2]
      _, idx, _ = kd.find((nx, ny, nz))
      for fn, fvals in fields.items():
        mapped_fields[fn].append(float(fvals[idx]) if idx < len(fvals) else 0.0)
    _IN_SITU_BINDINGS[obj.name] = {
      "fields": mapped_fields,
      "default_field": active_fname,
      "source": parsed_vtu.get("path", ""),
    }
    bound_count += 1
  return bound_count


def _bind_analytic_in_situ_gradient(
  target_patterns: list[str],
  field_name: str,
  vmin: float,
  vmax: float,
  axis: str = "x",
) -> int:
  """Bind a parametric solver field gradient (e.g. pandapipes ΔT/ΔP or rack thermal profile) directly onto matching 3D entities."""
  targets = _match_in_situ_targets(field_name, explicit_patterns=target_patterns)
  bound_count = 0
  for obj in targets:
    mesh = obj.data
    if not mesh.vertices:
      continue
    if obj.name not in _ORIGINAL_MATS:
      _ORIGINAL_MATS[obj.name] = list(mesh.materials)
    ax_idx = {"x": 0, "y": 1, "z": 2}.get(axis.lower(), 0)
    vals_axis = [v.co[ax_idx] for v in mesh.vertices]
    lo, hi = min(vals_axis), max(vals_axis)
    span = max(hi - lo, 1e-6)
    fvals = [vmin + ((c - lo) / span) * (vmax - vmin) for c in vals_axis]
    entry = _IN_SITU_BINDINGS.setdefault(obj.name, {"fields": {}, "default_field": field_name, "source": "field-map"})
    entry["fields"][field_name] = fvals
    entry["vmin"] = vmin
    entry["vmax"] = vmax
    bound_count += 1
  return bound_count


def _refresh_heatmap_colors(scene: bpy.types.Scene) -> None:
  props = scene.texsys_viewer
  mat = _get_or_create_heatmap_material(props.heatmap_emission)
  mode = getattr(props, "mapping_mode", "IN_SITU")
  show_slice = props.show_heatmap and mode in {"SLICE", "BOTH"}
  show_in_situ = props.show_heatmap and mode in {"IN_SITU", "BOTH"}

  # 1. Floating VTU slice objects
  col = bpy.data.collections.get(GROUP_HEATMAP)
  if col is not None:
    for obj in col.objects:
      if obj.type != "MESH" or obj.name not in _VTU_CACHE:
        continue
      obj.hide_viewport = not show_slice
      obj.hide_render = not show_slice
      if not show_slice:
        continue
      cache = _VTU_CACHE[obj.name]
      fields = cache["fields"]
      if not fields:
        continue
      fname = props.active_field if props.active_field in fields else next(iter(fields))
      vals = fields[fname]
      vmin = props.heatmap_min
      vmax = max(props.heatmap_max, vmin + 1e-4)
      mesh = obj.data
      ca = mesh.color_attributes.get("TexSysHeatmap")
      if ca is None:
        ca = mesh.color_attributes.new(name="TexSysHeatmap", type="FLOAT_COLOR", domain="POINT")
      for idx, val in enumerate(vals):
        if idx >= len(ca.data):
          break
        t = (val - vmin) / (vmax - vmin)
        r, g, b = _turbo_rgb(t)
        ca.data[idx].color = (r, g, b, 1.0)
      mesh.materials.clear()
      mesh.materials.append(mat)

  # 2. In-situ 3D entity surface mapping
  for obj_name, binding in _IN_SITU_BINDINGS.items():
    obj = bpy.data.objects.get(obj_name)
    if obj is None or obj.type != "MESH":
      continue
    mesh = obj.data
    if not show_in_situ:
      # Restore original material when heatmap is hidden or slice-only
      mesh.materials.clear()
      for m in _ORIGINAL_MATS.get(obj.name, []):
        mesh.materials.append(m)
      continue
    fields = binding["fields"]
    if not fields:
      continue
    fname = props.active_field if props.active_field in fields else binding.get("default_field") or next(iter(fields))
    vals = fields[fname]
    vmin = binding.get("vmin", props.heatmap_min)
    vmax = max(binding.get("vmax", props.heatmap_max), vmin + 1e-4)
    if fname == props.active_field and "vmin" not in binding:
      vmin = props.heatmap_min
      vmax = max(props.heatmap_max, vmin + 1e-4)
    ca = mesh.color_attributes.get("TexSysHeatmap")
    if ca is None:
      ca = mesh.color_attributes.new(name="TexSysHeatmap", type="FLOAT_COLOR", domain="POINT")
    for idx, val in enumerate(vals):
      if idx >= len(ca.data):
        break
      t = (val - vmin) / (vmax - vmin)
      r, g, b = _turbo_rgb(t)
      ca.data[idx].color = (r, g, b, 1.0)
    mesh.materials.clear()
    mesh.materials.append(mat)


def _load_vtu_as_heatmap_object(
  vtu_path: Path,
  *,
  name: str = "TexSys_Heatmap_Field",
  target_center: tuple[float, float, float] = (5.6, 1.35, 1.55),
  target_span_m: float = 2.6,
  vertical_display: bool = True,
) -> bpy.types.Object:
  parsed = _parse_ngsolve_vtu(vtu_path)
  pts = parsed["points"]
  faces = parsed["faces"]
  xs = [p[0] for p in pts]
  ys = [p[1] for p in pts]
  zs = [p[2] for p in pts]
  cx, cy, cz = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, (min(zs) + max(zs)) / 2.0
  span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1e-6)
  scale = target_span_m / span

  # Normalize and orient cleanly for 3D presentation (vertical floating slice over core equipment)
  norm_pts = []
  for x, y, z in pts:
    lx, ly, lz = (x - cx) * scale, (y - cy) * scale, (z - cz) * scale
    if vertical_display:
      norm_pts.append((target_center[0] + lx, target_center[1] + lz, target_center[2] + ly))
    else:
      norm_pts.append((target_center[0] + lx, target_center[1] + ly, target_center[2] + lz))

  mesh = bpy.data.meshes.new(f"{name}_Mesh")
  mesh.from_pydata(norm_pts, [], faces)
  mesh.update()
  obj = bpy.data.objects.new(name, mesh)
  _move_to_collection(obj, _ensure_collection(GROUP_HEATMAP))
  _VTU_CACHE[obj.name] = parsed
  return obj


def _classify_and_organize_scene() -> None:
  c_ext = _ensure_collection(GROUP_EXTERNAL)
  c_int = _ensure_collection(GROUP_INTERNAL)
  c_fit = _ensure_collection(GROUP_FITOUT)
  c_pts = _ensure_collection(GROUP_PORTS)

  for obj in list(bpy.data.objects):
    if obj.type in {"CAMERA", "LIGHT"}:
      continue
    name = obj.name.upper()
    if obj.type == "EMPTY":
      if any(k in name for k in ("POWER_FEED", "FWS_", "PE_GROUND", "OOB_", "LIFT_TWISTLOCK", "CONNECTIONPOINT")):
        _move_to_collection(obj, c_pts)
        obj.empty_display_type = "ARROWS"
        obj.empty_display_size = 0.25
      continue
    if obj.type != "MESH":
      continue
    if any(name.startswith(p) for p in ("EXT_", "ISO_CC_", "POST_", "BOTTOM_RAIL_", "TOP_RAIL_", "INT_LINING_", "INT_CEILING_")):
      _move_to_collection(obj, c_ext)
    elif any(name.startswith(p) for p in ("CHASSIS_", "INT_")):
      _move_to_collection(obj, c_int)
    elif name.startswith("FIT_") or "RACK" in name or "CDU" in name or "CRAH" in name or "BUS" in name or "PIPE" in name:
      _move_to_collection(obj, c_fit)
    else:
      _move_to_collection(obj, c_fit)


def _setup_lighting_and_camera(scene: bpy.types.Scene) -> None:
  # Clear default cube if present
  for obj in list(bpy.data.objects):
    if obj.name in {"Cube"}:
      bpy.data.objects.remove(obj, do_unlink=True)

  # Studio world lighting
  if scene.world is None:
    scene.world = bpy.data.worlds.new("TexSysWorld")
  scene.world.use_nodes = True
  bg = scene.world.node_tree.nodes.get("Background")
  if bg:
    bg.inputs["Color"].default_value = (0.12, 0.14, 0.17, 1.0)
    bg.inputs["Strength"].default_value = 1.2

  # Add key sun + soft fill
  if not any(o.type == "LIGHT" for o in bpy.data.objects):
    sun_data = bpy.data.lights.new("TexSys_KeySun", type="SUN")
    sun_data.energy = 2.6
    sun_obj = bpy.data.objects.new("TexSys_KeySun", sun_data)
    sun_obj.rotation_euler = (0.72, 0.22, -0.65)
    scene.collection.objects.link(sun_obj)

  # Frame isometric 3/4 view around scene bounds
  meshes = [o for o in bpy.data.objects if o.type == "MESH"]
  if meshes:
    mins = Vector((1e9, 1e9, 1e9))
    maxs = Vector((-1e9, -1e9, -1e9))
    for o in meshes:
      for corner in o.bound_box:
        wc = o.matrix_world @ Vector(corner)
        mins.x, mins.y, mins.z = min(mins.x, wc.x), min(mins.y, wc.y), min(mins.z, wc.z)
        maxs.x, maxs.y, maxs.z = max(maxs.x, wc.x), max(maxs.y, wc.y), max(maxs.z, wc.z)
    center = (mins + maxs) * 0.5
    diag = (maxs - mins).length
  else:
    center = Vector((6.0, 1.6, 1.6))
    diag = 14.0

  cam = scene.camera
  if cam is None:
    cam_data = bpy.data.cameras.new("TexSys_Cam")
    cam = bpy.data.objects.new("TexSys_Cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
  cam.location = center + Vector((-diag * 0.76, -diag * 0.92, diag * 0.52))
  direction = center - cam.location
  cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
  cam.data.lens = 35.0

  # Configure interactive 3D viewport to Material Preview and open N-Panel on TexSys tab
  for window in bpy.context.window_manager.windows:
    for area in window.screen.areas:
      if area.type == "VIEW_3D":
        for space in area.spaces:
          if space.type == "VIEW_3D":
            space.shading.type = "MATERIAL"
            space.show_region_ui = True
            space.clip_end = 500.0
            if space.region_3d:
              space.region_3d.view_location = center
              space.region_3d.view_distance = diag * 0.95
              space.region_3d.view_rotation = direction.to_track_quat("-Z", "Y")


def _on_external_mode_update(self: Any, context: bpy.types.Context) -> None:
  _apply_group_mode(GROUP_EXTERNAL, self.external_mode)


def _on_internal_mode_update(self: Any, context: bpy.types.Context) -> None:
  _apply_group_mode(GROUP_INTERNAL, self.internal_mode)


def _on_fitout_mode_update(self: Any, context: bpy.types.Context) -> None:
  _apply_group_mode(GROUP_FITOUT, self.fitout_mode)


def _on_heatmap_update(self: Any, context: bpy.types.Context) -> None:
  _refresh_heatmap_colors(context.scene)


def _on_ports_update(self: Any, context: bpy.types.Context) -> None:
  col = bpy.data.collections.get(GROUP_PORTS)
  if col:
    for obj in col.objects:
      obj.hide_viewport = not self.show_ports


def _field_items(self: Any, context: bpy.types.Context) -> list[tuple[str, str, str]]:
  items: list[tuple[str, str, str]] = []
  seen: set[str] = set()
  for cache in _VTU_CACHE.values():
    for fname in cache["fields"]:
      if fname not in seen:
        seen.add(fname)
        items.append((fname, fname, f"Simulation field {fname}"))
  for binding in _IN_SITU_BINDINGS.values():
    for fname in binding["fields"]:
      if fname not in seen:
        seen.add(fname)
        items.append((fname, fname, f"In-situ entity field {fname}"))
  return items or [("temp_c", "temp_c", "Temperature (C)")]


class TexSysViewerProperties(bpy.types.PropertyGroup):
  mode_items = [
    ("HERO", "Hero PBR", "Keep high-fidelity PBR materials"),
    ("CLAY", "Clay (White)", "Matte white clay background model"),
    ("GHOST", "Ghost (Translucent)", "Translucent white shell for X-ray inspection"),
    ("HIDDEN", "Hidden (Cutaway)", "Hide group to expose internal structure"),
  ]
  mapping_items = [
    ("IN_SITU", "In-Situ Entity Surface", "Map simulation fields directly onto matching 3D equipment meshes"),
    ("SLICE", "Floating VTU Slice", "Show standalone normalized VTU mesh slice"),
    ("BOTH", "In-Situ + Slice", "Show both in-situ mapped entities and floating VTU slice"),
  ]
  external_mode: bpy.props.EnumProperty(name="External Shell", items=mode_items, default="GHOST", update=_on_external_mode_update)
  internal_mode: bpy.props.EnumProperty(name="Internal Frame", items=mode_items, default="CLAY", update=_on_internal_mode_update)
  fitout_mode: bpy.props.EnumProperty(name="Core Equipment", items=mode_items, default="HERO", update=_on_fitout_mode_update)
  mapping_mode: bpy.props.EnumProperty(name="Field Mapping", items=mapping_items, default="IN_SITU", update=_on_heatmap_update)
  show_heatmap: bpy.props.BoolProperty(name="Show Simulation Heatmap", default=True, update=_on_heatmap_update)
  show_ports: bpy.props.BoolProperty(name="Show ConnectionPoints", default=True, update=_on_ports_update)
  active_field: bpy.props.EnumProperty(name="Field", items=_field_items, update=_on_heatmap_update)
  heatmap_min: bpy.props.FloatProperty(name="Scale Min", default=35.0, min=-50.0, max=500.0, update=_on_heatmap_update)
  heatmap_max: bpy.props.FloatProperty(name="Scale Max", default=85.0, min=-40.0, max=1000.0, update=_on_heatmap_update)
  heatmap_emission: bpy.props.FloatProperty(name="Glow", default=1.4, min=0.0, max=6.0, update=_on_heatmap_update)


class TEXSYS_OT_apply_preset(bpy.types.Operator):
  bl_idname = "texsys.apply_preset"
  bl_label = "Apply TexSys Visual Preset"
  preset: bpy.props.StringProperty(default="mixed")

  def execute(self, context: bpy.types.Context) -> set[str]:
    p = context.scene.texsys_viewer
    if self.preset == "mixed":
      p.external_mode = "GHOST"
      p.internal_mode = "CLAY"
      p.fitout_mode = "HERO"
      p.show_heatmap = True
    elif self.preset == "cutaway":
      p.external_mode = "HIDDEN"
      p.internal_mode = "CLAY"
      p.fitout_mode = "HERO"
      p.show_heatmap = True
    elif self.preset == "hero":
      p.external_mode = "HERO"
      p.internal_mode = "HERO"
      p.fitout_mode = "HERO"
      p.show_heatmap = False
    elif self.preset == "clay":
      p.external_mode = "CLAY"
      p.internal_mode = "CLAY"
      p.fitout_mode = "CLAY"
      p.show_heatmap = False
    return {"FINISHED"}


class TEXSYS_OT_set_selected_mode(bpy.types.Operator):
  bl_idname = "texsys.set_selected_mode"
  bl_label = "Override Selected Objects"
  mode: bpy.props.StringProperty(default="CLAY")

  def execute(self, context: bpy.types.Context) -> set[str]:
    clay = _get_or_create_clay_material()
    ghost = _get_or_create_ghost_material()
    for obj in context.selected_objects:
      if obj.type != "MESH":
        continue
      if obj.name not in _ORIGINAL_MATS:
        _ORIGINAL_MATS[obj.name] = list(obj.data.materials)
      obj.data.materials.clear()
      if self.mode == "CLAY":
        obj.data.materials.append(clay)
      elif self.mode == "GHOST":
        obj.data.materials.append(ghost)
      else:
        for m in _ORIGINAL_MATS.get(obj.name, []):
          obj.data.materials.append(m)
    return {"FINISHED"}


class TEXSYS_PT_main_panel(bpy.types.Panel):
  bl_label = "TexSys SimReady Control"
  bl_idname = "TEXSYS_PT_main_panel"
  bl_space_type = "VIEW_3D"
  bl_region_type = "UI"
  bl_category = "TexSys"

  def draw(self, context: bpy.types.Context) -> None:
    layout = self.layout
    props = context.scene.texsys_viewer

    box = layout.box()
    box.label(text="One-Click Engineering Presets", icon="SHADING_RENDERED")
    row = box.row(align=True)
    op = row.operator("texsys.apply_preset", text="Mixed (Clay+PBR+FEM)")
    op.preset = "mixed"
    op = row.operator("texsys.apply_preset", text="Cutaway")
    op.preset = "cutaway"
    row2 = box.row(align=True)
    op = row2.operator("texsys.apply_preset", text="Hero PBR")
    op.preset = "hero"
    op = row2.operator("texsys.apply_preset", text="Full Clay")
    op.preset = "clay"

    gbox = layout.box()
    gbox.label(text="Layer Display Modes", icon="OUTLINER_COLLECTION")
    gbox.prop(props, "external_mode", text="Outer Shell")
    gbox.prop(props, "internal_mode", text="Inner Frame")
    gbox.prop(props, "fitout_mode", text="Core MEP/IT")
    gbox.prop(props, "show_ports", text="ConnectionPoints")

    hbox = layout.box()
    hbox.label(text="L3 Simulation Heatmap (.vtu)", icon="MATERIAL")
    hbox.prop(props, "show_heatmap")
    hbox.prop(props, "mapping_mode")
    if props.show_heatmap and (_VTU_CACHE or _IN_SITU_BINDINGS):
      hbox.prop(props, "active_field")
      row = hbox.row(align=True)
      row.prop(props, "heatmap_min")
      row.prop(props, "heatmap_max")
      hbox.prop(props, "heatmap_emission")

    sbox = layout.box()
    sbox.label(text="Selected Object Override", icon="OBJECT_DATA")
    row = sbox.row(align=True)
    row.operator("texsys.set_selected_mode", text="Clay").mode = "CLAY"
    row.operator("texsys.set_selected_mode", text="Ghost").mode = "GHOST"
    row.operator("texsys.set_selected_mode", text="PBR").mode = "HERO"
    act = context.active_object
    if act is not None:
      sbox.label(text=f"Active: {act.name}")
      d = act.dimensions
      sbox.label(text=f"Size: {d.x:.2f} x {d.y:.2f} x {d.z:.2f} m")


CLASSES = (
  TexSysViewerProperties,
  TEXSYS_OT_apply_preset,
  TEXSYS_OT_set_selected_mode,
  TEXSYS_PT_main_panel,
)


def register() -> None:
  for cls in CLASSES:
    bpy.utils.register_class(cls)
  bpy.types.Scene.texsys_viewer = bpy.props.PointerProperty(type=TexSysViewerProperties)


def _run_cli_bootstrap() -> None:
  if "--" not in sys.argv:
    return
  args_raw = sys.argv[sys.argv.index("--") + 1 :]
  parser = argparse.ArgumentParser(add_help=False)
  parser.add_argument("--usd", type=str, default="")
  parser.add_argument("--vtu", type=str, default="")
  parser.add_argument("--field-map", type=str, default="")
  parser.add_argument("--mapping-mode", type=str, default="in_situ")
  parser.add_argument("--preset", type=str, default="mixed")
  parser.add_argument("--headless-render", type=str, default="")
  args, _ = parser.parse_known_args(args_raw)

  if args.usd:
    usd_path = Path(args.usd).expanduser().resolve()
    if usd_path.is_file():
      bpy.ops.wm.usd_import(filepath=str(usd_path))
      _classify_and_organize_scene()

  mode_norm = args.mapping_mode.strip().upper()
  if mode_norm not in {"IN_SITU", "SLICE", "BOTH"}:
    mode_norm = "IN_SITU"
  bpy.context.scene.texsys_viewer.mapping_mode = mode_norm

  if args.vtu:
    vtu_path = Path(args.vtu).expanduser().resolve()
    if vtu_path.is_file():
      obj = _load_vtu_as_heatmap_object(vtu_path, name="TexSys_L3_Simulation_Heatmap")
      cache = _VTU_CACHE[obj.name]
      if cache["fields"]:
        first_field = next(iter(cache["fields"]))
        vals = cache["fields"][first_field]
        bpy.context.scene.texsys_viewer.heatmap_min = round(min(vals), 2)
        bpy.context.scene.texsys_viewer.heatmap_max = round(max(vals), 2)
        bound = _bind_vtu_in_situ_to_meshes(cache, field_name=first_field)
        if bound == 0 and mode_norm == "IN_SITU":
          bpy.context.scene.texsys_viewer.mapping_mode = "SLICE"

  if args.field_map:
    fm_path = Path(args.field_map).expanduser().resolve()
    if fm_path.is_file():
      fm_doc = json.loads(fm_path.read_text(encoding="utf-8"))
      for entry in fm_doc.get("overlays", []):
        if entry.get("vtu"):
          ep = Path(str(entry["vtu"])).expanduser()
          if not ep.is_absolute():
            ep = (fm_path.parent / ep).resolve()
          if ep.is_file():
            parsed = _parse_ngsolve_vtu(ep)
            _bind_vtu_in_situ_to_meshes(
              parsed,
              field_name=entry.get("field"),
              target_patterns=entry.get("targets"),
            )
        elif entry.get("targets"):
          _bind_analytic_in_situ_gradient(
            target_patterns=list(entry["targets"]),
            field_name=str(entry.get("field", "temp_c")),
            vmin=float(entry.get("min", 25.0)),
            vmax=float(entry.get("max", 65.0)),
            axis=str(entry.get("axis", "x")),
          )

  _setup_lighting_and_camera(bpy.context.scene)
  bpy.ops.texsys.apply_preset(preset=args.preset)
  _refresh_heatmap_colors(bpy.context.scene)

  if args.headless_render:
    out_png = Path(args.headless_render).expanduser().resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 24
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.filepath = str(out_png)
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
  register()
  _run_cli_bootstrap()
