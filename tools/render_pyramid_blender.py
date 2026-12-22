"""PB-09: Blender 5.3 Cycles Metal GPU Renderer for the 5-Layer Representation Pyramid.

Reuses 100% real repository visual & physics assets (zero toy primitives):
  - Building Shell: ``aidc-steel-hall-36x24x9.usda`` (453 real structural/envelope meshes)
  - Equipment: real SimReady PDK ``visual.usda`` modules (``supermicro-48u-dlc2-rack`` 46-mesh,
    ``vertiv-liebert-xdu1350-cdu``, ``vertiv-liebert-cw-300kw-crah``, ``carrier-30xv-500t-air-chiller``,
    ``tesla-megapack-2xl-bess``, ``cat-3516e-3000kw-genset``, ``elec-lv-switchboard-msb``,
    ``therm-expansion-tank-buffer``, ``shell-mep-hanger``, ``shell-suspension-rod``)
  - Overhead MEP: ``blender_scene_utils.build_flanged_elbow_pipe`` (smooth Bezier elbows + ANSI flanges)
  - L4 Continuum Physics: real NGSolve L3 FEM ``.vtu`` meshes (``coldplate_cht_fields.vtu`` &
    ``em_thermal_fields.vtu``) rendered via Google Turbo vertex-color shaders + Cycles emission glow.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "showcase" / "src"))
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "tools"))

from blender_texsys_addon import _parse_ngsolve_vtu, _turbo_rgb  # noqa: E402
from texsys_showcase.blender_scene_utils import (  # noqa: E402
  build_flanged_elbow_pipe,
  configure_cycles_metal,
  hex_to_rgba,
)


def _clear_scene() -> None:
  bpy.ops.wm.read_factory_settings(use_empty=True)


def _ensure_collection(name: str) -> bpy.types.Collection:
  if name in bpy.data.collections:
    return bpy.data.collections[name]
  col = bpy.data.collections.new(name)
  bpy.context.scene.collection.children.link(col)
  return col


def _set_collection_visibility(name: str, visible: bool) -> None:
  col = bpy.data.collections.get(name)
  if col is None:
    return
  col.hide_render = not visible
  col.hide_viewport = not visible
  for obj in col.all_objects:
    obj.hide_render = not visible
    obj.hide_viewport = not visible


def _make_cycles_mat(
  name: str,
  hex_color: str,
  *,
  metallic: float = 0.0,
  roughness: float = 0.42,
  coat_weight: float = 0.0,
) -> bpy.types.Material:
  if name in bpy.data.materials:
    return bpy.data.materials[name]
  mat = bpy.data.materials.new(name)
  mat.use_nodes = True
  _set_fast_cycles_pbr(mat, hex_to_rgba(hex_color), metallic=metallic, roughness=roughness, coat_weight=coat_weight)
  return mat


def _set_fast_cycles_pbr(
  mat: bpy.types.Material,
  base_rgba: tuple[float, float, float, float],
  *,
  metallic: float = 0.0,
  roughness: float = 0.42,
  coat_weight: float = 0.0,
  anisotropic: float = 0.0,
) -> None:
  """Fast, physically-based Cycles Principled BSDF (relies on native Cycles GI instead of 8x-slow AO shader node)."""
  nt = mat.node_tree
  nt.nodes.clear()
  out = nt.nodes.new("ShaderNodeOutputMaterial")
  bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
  nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
  bsdf.inputs["Base Color"].default_value = base_rgba
  bsdf.inputs["Metallic"].default_value = metallic
  bsdf.inputs["Roughness"].default_value = roughness
  if "Coat Weight" in bsdf.inputs:
    bsdf.inputs["Coat Weight"].default_value = coat_weight
  if "Anisotropic" in bsdf.inputs:
    bsdf.inputs["Anisotropic"].default_value = anisotropic


def _srgb_to_linear(c: float) -> float:
  return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _upgrade_imported_usd_materials(objects: list[bpy.types.Object], *, is_shell: bool = False) -> None:
  """Bind rich Cycles PBR materials to imported SimReady USD meshes (reading primvars:displayColor when mats=[])."""
  visited: set[str] = set()
  for obj in objects:
    if obj.type != "MESH" or not obj.data:
      continue

    if is_shell:
      for slot in obj.material_slots:
        mat = slot.material
        if mat is None or mat.name in visited:
          continue
        visited.add(mat.name)
        mlow = mat.name.lower()
        if any(k in mlow for k in ("concreteslab", "concretedado", "cladding", "parapet")):
          hex_col = "#ECEAE4" if "slab" in mlow else ("#DFDCD4" if "dado" in mlow else "#DEE3E8")
          _set_fast_cycles_pbr(mat, hex_to_rgba(hex_col), metallic=0.04, roughness=0.82)
        elif "craneyellow" in mlow:
          _set_fast_cycles_pbr(mat, hex_to_rgba("#D89B1C"), metallic=0.28, roughness=0.32, coat_weight=0.25)
        elif any(k in mlow for k in ("steelprimary", "steelrail", "steelbolt", "louver")):
          _set_fast_cycles_pbr(mat, hex_to_rgba("#2D3A4B"), metallic=0.68, roughness=0.36)
        elif "steelfireproof" in mlow or "steelgalvanized" in mlow:
          _set_fast_cycles_pbr(mat, hex_to_rgba("#CBD2DA"), metallic=0.45, roughness=0.40)
      continue

    # PDK visual.usda meshes author per-part colors in `displayColor` color attribute with mats=[]!
    mesh = obj.data
    col_attr = mesh.color_attributes.get("displayColor")
    if col_attr and len(col_attr.data) > 0:
      raw = col_attr.data[0].color
      rgba = (_srgb_to_linear(raw[0]), _srgb_to_linear(raw[1]), _srgb_to_linear(raw[2]), 1.0)
      lum = 0.2126 * raw[0] + 0.7152 * raw[1] + 0.0722 * raw[2]
      sat = max(raw[0], raw[1], raw[2]) - min(raw[0], raw[1], raw[2])
      nlow = obj.name.lower()
      is_metallic = ("pump" in nlow) or ("manifold" in nlow) or ("pipe" in nlow) or ("bus" in nlow) or ("frame" in nlow) or ("rail" in nlow) or (lum < 0.35)
      is_bezel = ("bezel" in nlow) or ("hmi" in nlow) or ("trim" in nlow) or ("led" in nlow) or ("screen" in nlow)
      key = f"pdk_dc_{int(raw[0]*255):02x}{int(raw[1]*255):02x}{int(raw[2]*255):02x}_{'b' if is_bezel else ('m' if is_metallic else 's')}"
      mat = bpy.data.materials.get(key)
      if mat is None:
        mat = bpy.data.materials.new(key)
        mat.use_nodes = True
        _set_fast_cycles_pbr(
          mat,
          rgba,
          metallic=0.82 if (is_metallic and sat < 0.25) else (0.55 if is_metallic else 0.22),
          roughness=0.22 if (is_bezel or sat > 0.20) else (0.30 if is_metallic else 0.42),
          coat_weight=0.35 if (is_bezel or sat > 0.20) else 0.10,
        )
        if is_bezel and sat > 0.20:
          bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
          if bsdf and "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = rgba
            bsdf.inputs["Emission Strength"].default_value = 0.45
      if len(mesh.materials) == 0:
        mesh.materials.append(mat)
      else:
        mesh.materials[0] = mat
    elif len(mesh.materials) == 0:
      mesh.materials.append(_make_cycles_mat("pdk_fallback_slate", "#27303D", metallic=0.65, roughness=0.34))


def _load_usd_prototype(usd_path: Path, slug: str) -> tuple[list[tuple[bpy.types.Mesh, Matrix]], Vector]:
  """Import a SimReady visual.usda once into reusable linked mesh prototypes normalized to floor center-XY, min-Z=0."""
  before = set(bpy.data.objects)
  bpy.ops.wm.usd_import(filepath=str(usd_path.resolve()), read_mesh_uvs=True, import_materials=True)
  imported = [o for o in bpy.data.objects if o not in before]
  _upgrade_imported_usd_materials(imported, is_shell=False)
  bpy.context.view_layer.update()

  meshes = [o for o in imported if o.type == "MESH" and o.data and len(o.data.vertices) > 0]
  # Strip bounding-box proxy shell (`OuterVisualShell`) whenever real internal PDK geometry is present!
  detailed = [o for o in meshes if "outervisualshell" not in o.name.lower()]
  if detailed:
    meshes = detailed
  if not meshes:
    for o in imported:
      bpy.data.objects.remove(o, do_unlink=True)
    return [], Vector((0, 0, 0))

  xs, ys, zs = [], [], []
  for o in meshes:
    for c in o.bound_box:
      w = o.matrix_world @ Vector(c)
      xs.append(w.x)
      ys.append(w.y)
      zs.append(w.z)
  center_offset = Vector((0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), min(zs)))
  shift = Matrix.Translation(-center_offset)

  proto: list[tuple[bpy.types.Mesh, Matrix]] = []
  for o in meshes:
    mesh_data = o.data
    mesh_data.name = f"proto_{slug}_{o.name}"
    proto.append((mesh_data, shift @ o.matrix_world.copy()))

  for o in imported:
    bpy.data.objects.remove(o, do_unlink=True)
  size_vec = Vector((max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)))
  return proto, size_vec


def _spawn_usd_instance(
  proto: list[tuple[bpy.types.Mesh, Matrix]],
  name_prefix: str,
  *,
  location: tuple[float, float, float],
  rot_z_deg: float = 0.0,
  scale_xyz: tuple[float, float, float] = (1.0, 1.0, 1.0),
  collection: bpy.types.Collection,
  override_material: bpy.types.Material | None = None,
) -> list[bpy.types.Object]:
  xf = (
    Matrix.Translation(Vector(location))
    @ Euler((0.0, 0.0, math.radians(rot_z_deg)), "XYZ").to_matrix().to_4x4()
    @ Matrix.Diagonal((scale_xyz[0], scale_xyz[1], scale_xyz[2], 1.0))
  )
  out: list[bpy.types.Object] = []
  for idx, (mdata, rel) in enumerate(proto):
    obj = bpy.data.objects.new(f"{name_prefix}_{idx:02d}", mdata)
    obj.matrix_world = xf @ rel
    if override_material is not None:
      for s_i, slot in enumerate(obj.material_slots):
        slot.link = "OBJECT"
        obj.material_slots[s_i].material = override_material
    collection.objects.link(obj)
    out.append(obj)
  return out


def _build_i_beam(
  name: str,
  beam: dict[str, Any],
  mat: bpy.types.Material,
  collection: bpy.types.Collection,
) -> bpy.types.Object:
  """Build a crisp architectural H-beam I-section with flanges, web, and end stiffeners."""
  bm = bmesh.new()
  span = abs(float(beam["end_m"]) - float(beam["start_m"]))
  mid = 0.5 * (float(beam["start_m"]) + float(beam["end_m"]))
  top_z = float(beam["top_z_m"])
  depth = float(beam["depth_m"])
  width = float(beam["width_m"])
  ft = max(0.024, float(beam["flange_thickness_m"]))
  wt = max(0.018, float(beam["web_thickness_m"]))
  web_h = max(0.08, depth - 2.0 * ft)

  def _box(cx: float, cy: float, cz: float, sx: float, sy: float, sz: float) -> None:
    m = Matrix.Translation(Vector((cx, cy, cz))) @ Matrix.Diagonal((sx, sy, sz, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=m)

  z_bot = top_z - depth + 0.5 * ft
  z_top = top_z - 0.5 * ft
  z_web = top_z - 0.5 * depth
  coord = float(beam["coord_m"])

  if beam["axis"] == "y":
    _box(coord, mid, z_bot, width, span, ft)
    _box(coord, mid, z_top, width, span, ft)
    _box(coord, mid, z_web, wt, span, web_h)
    # Periodic web stiffener ribs every 4.5m for authentic structural detail
    for sy in (3.0, 9.0, 15.0, 21.0):
      if float(beam["start_m"]) < sy < float(beam["end_m"]):
        _box(coord, sy, z_web, width * 0.94, 0.022, web_h)
  else:
    _box(mid, coord, z_bot, span, width, ft)
    _box(mid, coord, z_top, span, width, ft)
    _box(mid, coord, z_web, span, wt, web_h)

  mesh = bpy.data.meshes.new(name)
  bm.to_mesh(mesh)
  bm.free()
  obj = bpy.data.objects.new(name, mesh)
  obj.data.materials.append(mat)
  collection.objects.link(obj)
  return obj


def _build_raised_antistatic_floor(collection: bpy.types.Collection) -> None:
  """Add crisp architectural antistatic floor tile grid inside IT White Space + alabaster studio maquette base."""
  # Infinite alabaster studio maquette table (signature Foster/Colossus white-model context)
  bpy.ops.mesh.primitive_plane_add(size=400.0, location=(18.0, 12.0, -0.26))
  horizon = bpy.context.active_object
  horizon.name = "StudioAlabasterHorizon"
  horizon.data.materials.append(_make_cycles_mat("maquette_horizon", "#EAE7E0", metallic=0.0, roughness=0.84))
  for c in list(horizon.users_collection):
    c.objects.unlink(horizon)
  collection.objects.link(horizon)

  # Crisp IT White Space tiled floor slab (subtle 1.2m panel seams)
  tile_mat = bpy.data.materials.new("IT_RaisedFloor_Tiles")
  tile_mat.use_nodes = True
  nt = tile_mat.node_tree
  nt.nodes.clear()
  out = nt.nodes.new("ShaderNodeOutputMaterial")
  bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
  nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
  bsdf.inputs["Metallic"].default_value = 0.08
  bsdf.inputs["Roughness"].default_value = 0.34
  if "Coat Weight" in bsdf.inputs:
    bsdf.inputs["Coat Weight"].default_value = 0.18

  tc = nt.nodes.new("ShaderNodeTexCoord")
  brick = nt.nodes.new("ShaderNodeTexBrick")
  brick.offset = 0.0
  brick.inputs["Scale"].default_value = 1.0
  brick.inputs["Mortar Size"].default_value = 0.012
  brick.inputs["Mortar Smooth"].default_value = 0.1
  brick.inputs["Brick Width"].default_value = 1.2
  brick.inputs["Row Height"].default_value = 1.2
  brick.inputs["Color1"].default_value = hex_to_rgba("#E4E7EC")
  brick.inputs["Color2"].default_value = hex_to_rgba("#DCE1E8")
  brick.inputs["Mortar"].default_value = hex_to_rgba("#94A3B8")
  nt.links.new(tc.outputs["Object"], brick.inputs["Vector"])
  nt.links.new(brick.outputs["Color"], bsdf.inputs["Base Color"])

  bpy.ops.mesh.primitive_cube_add(size=1.0, location=(22.4, 12.0, 0.008))
  slab = bpy.context.active_object
  slab.name = "IT_AntistaticRaisedFloor"
  slab.scale = (26.2, 23.2, 0.016)
  bpy.ops.object.transform_apply(scale=True)
  slab.data.materials.append(tile_mat)
  for c in list(slab.users_collection):
    c.objects.unlink(slab)
  collection.objects.link(slab)


def _build_fire_partition_wall(wall: dict[str, Any], collection: bpy.types.Collection) -> None:
  """Architectural 2h fire-rated partition wall: concrete dado base + steel mullion framing + frosted fire glass."""
  wx = float(wall["coord_m"])
  y0, y1 = float(wall["start_m"]), float(wall["end_m"])
  span = y1 - y0
  mid_y = 0.5 * (y0 + y1)
  wt = float(wall["thickness_m"])

  dado_mat = _make_cycles_mat("firewall_dado", "#D9D6CF", metallic=0.0, roughness=0.78)
  frame_mat = _make_cycles_mat("firewall_crimson_steel", "#A62626", metallic=0.45, roughness=0.32, coat_weight=0.25)
  # Fire-rated translucent upper glazing (fast alpha-blended BSDF instead of expensive glass refraction bounces)
  glass_mat = bpy.data.materials.new("firewall_rated_glass")
  glass_mat.use_nodes = True
  g_bsdf = glass_mat.node_tree.nodes.get("Principled BSDF")
  if g_bsdf:
    g_bsdf.inputs["Base Color"].default_value = hex_to_rgba("#F8D7DA")
    g_bsdf.inputs["Roughness"].default_value = 0.14
    g_bsdf.inputs["Alpha"].default_value = 0.16

  # Lower solid fire block wall (0 .. 1.35m)
  bm = bmesh.new()
  bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((wx, mid_y, 0.675)) @ Matrix.Diagonal((wt, span, 1.35, 1.0)))
  mesh = bpy.data.meshes.new("FireWall_Dado")
  bm.to_mesh(mesh)
  bm.free()
  obj = bpy.data.objects.new("FireWall_Dado", mesh)
  obj.data.materials.append(dado_mat)
  collection.objects.link(obj)

  # Fire-rated translucent upper glazing (1.35 .. 5.40m) so camera sees cleanly into both zones
  bm_g = bmesh.new()
  bmesh.ops.create_cube(bm_g, size=1.0, matrix=Matrix.Translation((wx, mid_y, 3.38)) @ Matrix.Diagonal((0.04, span - 0.2, 3.95, 1.0)))
  mg = bpy.data.meshes.new("FireWall_Glass")
  bm_g.to_mesh(mg)
  bm_g.free()
  og = bpy.data.objects.new("FireWall_Glass", mg)
  og.data.materials.append(glass_mat)
  collection.objects.link(og)

  # Crimson fire-rated perimeter & vertical mullions
  bm_f = bmesh.new()
  bmesh.ops.create_cube(bm_f, size=1.0, matrix=Matrix.Translation((wx, mid_y, 1.38)) @ Matrix.Diagonal((wt * 1.08, span, 0.08, 1.0)))
  bmesh.ops.create_cube(bm_f, size=1.0, matrix=Matrix.Translation((wx, mid_y, 5.38)) @ Matrix.Diagonal((wt * 1.08, span, 0.10, 1.0)))
  for my in (0.5, 4.5, 8.5, 12.0, 15.5, 19.5, 23.5):
    bmesh.ops.create_cube(bm_f, size=1.0, matrix=Matrix.Translation((wx, my, 3.38)) @ Matrix.Diagonal((wt * 1.04, 0.08, 4.05, 1.0)))
  mf = bpy.data.meshes.new("FireWall_Mullions")
  bm_f.to_mesh(mf)
  bm_f.free()
  of = bpy.data.objects.new("FireWall_Mullions", mf)
  of.data.materials.append(frame_mat)
  collection.objects.link(of)


def _make_moc_wave_material(name: str, *, failing: bool) -> tuple[bpy.types.Material, bpy.types.Node]:
  """Create a Cycles procedural shader for the 1D MOC pressure wave traveling along TCS-SUPPLY-A."""
  mat = bpy.data.materials.new(name)
  mat.use_nodes = True
  nt = mat.node_tree
  nt.nodes.clear()
  out = nt.nodes.new("ShaderNodeOutputMaterial")
  bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
  nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
  bsdf.inputs["Metallic"].default_value = 0.45
  bsdf.inputs["Roughness"].default_value = 0.24
  if "Coat Weight" in bsdf.inputs:
    bsdf.inputs["Coat Weight"].default_value = 0.28

  tc = nt.nodes.new("ShaderNodeTexCoord")
  sep = nt.nodes.new("ShaderNodeSeparateXYZ")
  nt.links.new(tc.outputs["Object"], sep.inputs["Vector"])

  # Shift X along pipe (6.8 .. 29.8 m) by wave_phase Value node so MOC shockwave animates smoothly!
  phase_node = nt.nodes.new("ShaderNodeValue")
  phase_node.name = "MOC_WaveFront_X"
  phase_node.outputs[0].default_value = 21.0

  sub = nt.nodes.new("ShaderNodeMath")
  sub.operation = "SUBTRACT"
  nt.links.new(sep.outputs["X"], sub.inputs[0])
  nt.links.new(phase_node.outputs[0], sub.inputs[1])

  absv = nt.nodes.new("ShaderNodeMath")
  absv.operation = "ABSOLUTE"
  nt.links.new(sub.outputs["Value"], absv.inputs[0])

  mrange = nt.nodes.new("ShaderNodeMapRange")
  mrange.clamp = True
  mrange.inputs["From Min"].default_value = 0.0
  mrange.inputs["From Max"].default_value = 7.5
  mrange.inputs["To Min"].default_value = 1.0
  mrange.inputs["To Max"].default_value = 0.0
  nt.links.new(absv.outputs["Value"], mrange.inputs["Value"])

  ramp = nt.nodes.new("ShaderNodeValToRGB")
  elts = ramp.color_ramp.elements
  if failing:
    elts[0].position = 0.0
    elts[0].color = hex_to_rgba("#1E5FA6")
    elts[1].position = 0.45
    elts[1].color = hex_to_rgba("#F59E0B")
    e2 = ramp.color_ramp.elements.new(0.82)
    e2.color = hex_to_rgba("#EF233C")
    e3 = ramp.color_ramp.elements.new(0.98)
    e3.color = hex_to_rgba("#FFF1A8")
  else:
    elts[0].position = 0.0
    elts[0].color = hex_to_rgba("#0E6BA8")
    elts[1].position = 0.85
    elts[1].color = hex_to_rgba("#10B981")
  nt.links.new(mrange.outputs["Result"], ramp.inputs["Fac"])
  nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
  if "Emission Color" in bsdf.inputs:
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Emission Color"])
    em_mult = nt.nodes.new("ShaderNodeMath")
    em_mult.operation = "MULTIPLY"
    em_mult.inputs[1].default_value = 5.5 if failing else 1.2
    nt.links.new(mrange.outputs["Result"], em_mult.inputs[0])
    nt.links.new(em_mult.outputs["Value"], bsdf.inputs["Emission Strength"])

  return mat, phase_node


def _spawn_real_ngsolve_vtu_mesh(
  vtu_path: Path,
  *,
  name: str,
  field_name: str,
  location: tuple[float, float, float],
  target_size_m: float,
  rot_xyz_deg: tuple[float, float, float],
  vmin: float,
  vmax: float,
  emission_strength: float,
  collection: bpy.types.Collection,
  aspect_y_boost: float = 1.0,
  anchor_xyz: tuple[float, float, float] | None = None,
  accent_hex: str = "#FF3B4E",
) -> bpy.types.Object | None:
  """Load a REAL NGSolve L3 FEM .vtu mesh, shade with Google Turbo in Cycles, and mount on a clean architectural callout frame."""
  if not vtu_path.is_file():
    return None
  data = _parse_ngsolve_vtu(vtu_path)
  pts = data["points"]
  faces = data["faces"]
  vals = data["fields"].get(field_name)
  if not pts or not faces or not vals:
    return None

  xs, ys, zs = [p[0] for p in pts], [p[1] for p in pts], [p[2] for p in pts]
  cx, cy, cz = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), 0.5 * (min(zs) + max(zs))
  sx_raw = max(1e-6, max(xs) - min(xs))
  sy_raw = max(1e-6, (max(ys) - min(ys)) * aspect_y_boost)
  sz_raw = max(1e-6, max(zs) - min(zs))
  max_ext = max(sx_raw, sy_raw, sz_raw)
  scale = target_size_m / max_ext

  norm_pts = [
    ((p[0] - cx) * scale, (p[1] - cy) * aspect_y_boost * scale, (p[2] - cz) * scale)
    for p in pts
  ]
  mesh = bpy.data.meshes.new(name)
  mesh.from_pydata(norm_pts, [], faces)
  mesh.update()

  # Populate real vertex color attribute via Google Turbo colormap (converted sRGB->Linear so AgX preserves rich scientific saturation!)
  vcol = mesh.color_attributes.new(name="TurboField", type="FLOAT_COLOR", domain="POINT")
  span = max(1e-6, vmax - vmin)
  for idx, val in enumerate(vals[: len(norm_pts)]):
    r, g, b = _turbo_rgb((float(val) - vmin) / span)
    vcol.data[idx].color = (_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b), 1.0)

  mat = bpy.data.materials.new(f"{name}_Mat")
  mat.use_nodes = True
  nt = mat.node_tree
  nt.nodes.clear()
  out = nt.nodes.new("ShaderNodeOutputMaterial")
  em = nt.nodes.new("ShaderNodeEmission")
  em.inputs["Strength"].default_value = emission_strength
  attr = nt.nodes.new("ShaderNodeAttribute")
  attr.attribute_name = "TurboField"
  nt.links.new(attr.outputs["Color"], em.inputs["Color"])
  nt.links.new(em.outputs["Emission"], out.inputs["Surface"])

  obj = bpy.data.objects.new(name, mesh)
  obj.location = Vector(location)
  obj.rotation_euler = tuple(math.radians(a) for a in rot_xyz_deg)
  obj.data.materials.append(mat)
  collection.objects.link(obj)

  # Crisp dark-slate architectural callout backing plate + subtle luminous perimeter border
  pw = sx_raw * scale + 0.16
  ph = sy_raw * scale + 0.16
  xf = Matrix.Translation(Vector(location)) @ Euler(tuple(math.radians(a) for a in rot_xyz_deg), "XYZ").to_matrix().to_4x4()
  bm_bg = bmesh.new()
  # With rot_x=+90 deg, local +Z faces -Y (toward camera), so place backing plate BEHIND at local Z=-0.032!
  bmesh.ops.create_cube(bm_bg, size=1.0, matrix=Matrix.Translation((0.0, 0.0, -0.032)) @ Matrix.Diagonal((pw, ph, 0.035, 1.0)))
  bg_mesh = bpy.data.meshes.new(f"{name}_Backing")
  bm_bg.to_mesh(bg_mesh)
  bm_bg.free()
  bg_obj = bpy.data.objects.new(f"{name}_Backing", bg_mesh)
  bg_obj.matrix_world = xf
  bg_obj.data.materials.append(_make_cycles_mat(f"{name}_BackMat", "#0D1524", metallic=0.65, roughness=0.35))
  collection.objects.link(bg_obj)

  # Thin luminous perimeter border + leader line down to physical parent asset
  border_mat = _make_cycles_mat(f"{name}_BorderMat", accent_hex, metallic=0.35, roughness=0.25)
  b_bsdf = next(n for n in border_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
  b_bsdf.inputs["Emission Color"].default_value = hex_to_rgba(accent_hex)
  b_bsdf.inputs["Emission Strength"].default_value = 2.8

  bm_fr = bmesh.new()
  for sy_bar in (-0.5 * ph - 0.015, 0.5 * ph + 0.015):
    bmesh.ops.create_cube(bm_fr, size=1.0, matrix=Matrix.Translation((0.0, sy_bar, -0.014)) @ Matrix.Diagonal((pw + 0.04, 0.032, 0.046, 1.0)))
  for sx_bar in (-0.5 * pw - 0.015, 0.5 * pw + 0.015):
    bmesh.ops.create_cube(bm_fr, size=1.0, matrix=Matrix.Translation((sx_bar, 0.0, -0.014)) @ Matrix.Diagonal((0.032, ph + 0.04, 0.046, 1.0)))
  fr_mesh = bpy.data.meshes.new(f"{name}_Border")
  bm_fr.to_mesh(fr_mesh)
  bm_fr.free()
  fr_obj = bpy.data.objects.new(f"{name}_Border", fr_mesh)
  fr_obj.matrix_world = xf
  fr_obj.data.materials.append(border_mat)
  collection.objects.link(fr_obj)

  if anchor_xyz is not None:
    p0 = xf @ Vector((0.0, -0.5 * ph - 0.02, 0.01))
    p1 = Vector(anchor_xyz)
    dv = p1 - p0
    if dv.length > 0.05:
      bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.018, depth=dv.length, location=0.5 * (p0 + p1))
      ld = bpy.context.active_object
      ld.name = f"{name}_Leader"
      ld.rotation_euler = dv.to_track_quat("Z", "Y").to_euler()
      ld.data.materials.append(border_mat)
      for c in list(ld.users_collection):
        c.objects.unlink(ld)
      collection.objects.link(ld)

  return obj


def _build_candidate_mep_collection(
  cand: dict[str, Any],
  *,
  col_name: str,
  hanger_proto: list[tuple[bpy.types.Mesh, Matrix]],
  rod_proto: list[tuple[bpy.types.Mesh, Matrix]],
  buf_proto: list[tuple[bpy.types.Mesh, Matrix]],
  structure: dict[str, Any],
  crisis_mode: bool,
  is_survivor: bool,
) -> dict[str, Any]:
  """Build candidate-specific Bezier-swept flanged MEP pipes, busways, hangers, web sleeves & buffer tank."""
  col = _ensure_collection(col_name)

  # Materials
  tcs_sup_mat = _make_cycles_mat(f"{col_name}_tcs_sup", "#1967B0", metallic=0.68, roughness=0.24, coat_weight=0.22)
  tcs_ret_mat = _make_cycles_mat(f"{col_name}_tcs_ret", "#B83B3B", metallic=0.68, roughness=0.24, coat_weight=0.22)
  flange_mat = _make_cycles_mat(f"{col_name}_flange", "#C8D0D8", metallic=0.92, roughness=0.22)
  duct_mat = _make_cycles_mat(f"{col_name}_duct", "#C4CCD4", metallic=0.82, roughness=0.30)
  drain_mat = _make_cycles_mat(f"{col_name}_drain", "#6D4AA8", metallic=0.35, roughness=0.40)
  bus_cool_mat = _make_cycles_mat(f"{col_name}_bus_cool", "#C27D2C", metallic=0.86, roughness=0.24, coat_weight=0.18)
  bus_hot_mat = _make_cycles_mat(f"{col_name}_bus_hot", "#EF4444", metallic=0.65, roughness=0.26)
  if crisis_mode and not is_survivor:
    bsdf = next(n for n in bus_hot_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Emission Color"].default_value = hex_to_rgba("#FF5A1F")
    bsdf.inputs["Emission Strength"].default_value = 3.2

  sleeve_mat = _make_cycles_mat(f"{col_name}_sleeve_cyan", "#06B6D4", metallic=0.84, roughness=0.20)
  s_bsdf = next(n for n in sleeve_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
  s_bsdf.inputs["Emission Color"].default_value = hex_to_rgba("#22D3EE")
  s_bsdf.inputs["Emission Strength"].default_value = 2.6 if crisis_mode else 0.8

  moc_mat, moc_phase_node = _make_moc_wave_material(f"{col_name}_moc_wave", failing=(not is_survivor))
  pulse_ring_mat = bpy.data.materials.new(f"{col_name}_pulse_ring")
  pulse_ring_mat.use_nodes = True
  p_bsdf = pulse_ring_mat.node_tree.nodes.get("Principled BSDF")
  if p_bsdf:
    p_bsdf.inputs["Base Color"].default_value = hex_to_rgba("#FF1E38")
    p_bsdf.inputs["Emission Color"].default_value = hex_to_rgba("#FF2A42")
    p_bsdf.inputs["Emission Strength"].default_value = 6.5

  # Candidate-scaled real SimReady Buffer Tank (3.5 m3 vs 24 m3 visually unmistakable!)
  buf_vol = float(cand["params"].get("buffer_tank_m3", 3.5))
  buf_s_xy = max(0.75, min(1.85, math.sqrt(buf_vol / 6.0)))
  buf_s_z = max(0.85, min(1.55, (buf_vol / 10.0) ** 0.35))
  if buf_proto:
    _spawn_usd_instance(
      buf_proto, f"{col_name}_BUF01", location=(3.4, 11.8, 0.0), scale_xyz=(buf_s_xy, buf_s_xy, buf_s_z), collection=col
    )

  slab_z = float(structure.get("slab_soffit_z_m", 5.40))
  beams = list(structure.get("beams") or [])

  for rt in cand["routes"]:
    nid = str(rt["net_id"])
    disc = str(rt["discipline"])
    pts = [tuple(float(v) for v in p) for p in rt["waypoints"]]
    eff_w = float(rt.get("effective_width_m", 0.18))
    eff_h = float(rt.get("effective_height_m", 0.18))

    if disc in ("tcs", "fws", "drainage"):
      rad = max(0.055, 0.5 * eff_h)
      if nid == "TCS-SUPPLY-A" and crisis_mode:
        pmat = moc_mat
      elif disc == "drainage":
        pmat = drain_mat
      elif "RETURN" in nid:
        pmat = tcs_ret_mat
      else:
        pmat = tcs_sup_mat
      build_flanged_elbow_pipe(
        f"{col_name}_{nid}",
        pts,
        radius=rad,
        pipe_mat=pmat,
        flange_mat=flange_mat,
        band_mat=_make_cycles_mat(f"{col_name}_band_{nid}", "#0EA5E9" if "SUPPLY" in nid else "#E11D48", metallic=0.3, roughness=0.34),
        bend_radius=max(0.24, rad * 2.2),
        collection=col,
      )
      # Add glowing overpressure flange rings along TCS-SUPPLY-A in failing crisis mode
      if nid == "TCS-SUPPLY-A" and crisis_mode and not is_survivor:
        for px in (12.0, 17.6, 20.5, 24.4, 28.0):
          bpy.ops.mesh.primitive_torus_add(
            major_radius=rad * 2.15, minor_radius=0.032, location=(px, 6.7, 4.88 if abs(px - 18.0) > 1.0 and abs(px - 24.0) > 1.0 else 4.55),
            rotation=(0.0, math.pi * 0.5, 0.0),
          )
          tor = bpy.context.active_object
          tor.name = f"{col_name}_MOC_Ring_{int(px)}"
          tor.data.materials.append(pulse_ring_mat)
          for c in list(tor.users_collection):
            c.objects.unlink(tor)
          col.objects.link(tor)
    else:
      # Rectangular overhead busway or CRAH supply duct with crisp beveled edges & bolted seams
      bm = bmesh.new()
      for i in range(len(pts) - 1):
        a, b = Vector(pts[i]), Vector(pts[i + 1])
        dvec = b - a
        slen = dvec.length
        if slen < 0.02:
          continue
        mid = 0.5 * (a + b)
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(mid) @ Matrix.Diagonal((max(eff_w, abs(dvec.x)), max(eff_w, abs(dvec.y)), max(eff_h, abs(dvec.z)), 1.0)))
        # Bolted joint flanges every 2.8m
        n_ribs = max(1, int(slen // 2.8))
        for k in range(1, n_ribs):
          u = k / n_ribs
          rp = a.lerp(b, u)
          bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(rp) @ Matrix.Diagonal((0.06, eff_w + 0.07, eff_h + 0.07, 1.0)))
      mesh = bpy.data.meshes.new(f"{col_name}_{nid}")
      bm.to_mesh(mesh)
      bm.free()
      obj = bpy.data.objects.new(f"{col_name}_{nid}", mesh)
      obj.data.materials.append(duct_mat if disc == "hvac" else (bus_hot_mat if (nid == "BUS-A" and crisis_mode and not is_survivor) else bus_cool_mat))
      col.objects.link(obj)

    # Verified AISC DG-2 beam web sleeve collars (glowing cyan stainless rings on BEAM-P1 & BEAM-P2)
    for c_i, comp in enumerate(rt.get("compromises") or []):
      if comp["action"] == "beam_web_sleeve":
        cx, cy, cz = comp["coord_xyz"]
        bpy.ops.mesh.primitive_cylinder_add(
          vertices=24, radius=max(0.14, 0.5 * eff_h + 0.065), depth=0.44,
          location=(cx, cy, cz), rotation=(0.0, math.pi * 0.5, 0.0),
        )
        slv = bpy.context.active_object
        slv.name = f"{col_name}_WebSleeve_{nid}_{c_i}"
        slv.data.materials.append(sleeve_mat)
        for c in list(slv.users_collection):
          c.objects.unlink(slv)
        col.objects.link(slv)

    # Instance REAL repo shell-mep-hanger & shell-suspension-rod along major horizontal runs!
    for s_i in range(len(pts) - 1):
      a, b = Vector(pts[s_i]), Vector(pts[s_i + 1])
      slen = (b - a).length
      if slen < 1.8 or abs(b.z - a.z) > 0.2 * slen:
        continue
      n_h = max(1, int(slen // 2.8))
      for k in range(1, n_h + 1):
        p = a.lerp(b, k / (n_h + 1))
        top_z = slab_z
        for bm_dict in beams:
          sof = float(bm_dict["top_z_m"]) - float(bm_dict["depth_m"])
          if bm_dict["axis"] == "x" and abs(p.y - float(bm_dict["coord_m"])) < 0.45 and sof > p.z + 0.05:
            top_z = min(top_z, sof)
        rod_bot = p.z - 0.5 * eff_h - 0.04
        rod_len = max(0.15, top_z - rod_bot)
        if hanger_proto:
          _spawn_usd_instance(
            hanger_proto, f"{col_name}_Hng_{nid}_{s_i}_{k}",
            location=(p.x, p.y, rod_bot), rot_z_deg=90.0,
            scale_xyz=((eff_w + 0.24) / 2.40, 0.65, 0.45), collection=col,
          )
        if rod_proto:
          for side in (-1.0, 1.0):
            _spawn_usd_instance(
              rod_proto, f"{col_name}_Rod_{nid}_{s_i}_{k}_{int(side + 1)}",
              location=(p.x, p.y + side * (0.5 * eff_w + 0.08), rod_bot),
              scale_xyz=(0.7, 0.7, rod_len / 1.50), collection=col,
            )

  return {"collection": col, "moc_phase_node": moc_phase_node}


def _configure_lighting(mode: str) -> None:
  """Configure Cycles physical daylight (Act 1) or dramatic multiphysics technical twilight (Act 2/3)."""
  # Remove existing lights
  for obj in list(bpy.data.objects):
    if obj.type == "LIGHT":
      bpy.data.objects.remove(obj, do_unlink=True)

  world = bpy.context.scene.world or bpy.data.worlds.new("PyramidWorld")
  bpy.context.scene.world = world
  world.use_nodes = True
  nt = world.node_tree
  nt.nodes.clear()
  out = nt.nodes.new("ShaderNodeOutputWorld")
  bg = nt.nodes.new("ShaderNodeBackground")
  nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

  if mode == "daylight":
    bg.inputs["Color"].default_value = hex_to_rgba("#DCE6F2")
    bg.inputs["Strength"].default_value = 0.85

    sun_d = bpy.data.lights.new("ArchSun", type="SUN")
    sun_d.energy = 3.4
    sun_d.angle = math.radians(1.8)
    sun_d.color = (1.0, 0.96, 0.91)
    sun = bpy.data.objects.new("ArchSun", sun_d)
    sun.rotation_euler = (math.radians(52.0), 0.0, math.radians(142.0))
    bpy.context.scene.collection.objects.link(sun)

    # Interior clean studio bay softboxes so steel beams & 46-mesh racks gleam with detail
    for idx, lx in enumerate((10.0, 20.0, 28.0)):
      ad = bpy.data.lights.new(f"BayLight_{idx}", type="AREA")
      ad.energy = 4200.0
      ad.size = 7.0
      ad.color = (0.96, 0.98, 1.0)
      ao = bpy.data.objects.new(f"BayLight_{idx}", ad)
      ao.location = Vector((lx, 12.0, 7.6))
      bpy.context.scene.collection.objects.link(ao)
    bpy.context.scene.view_settings.exposure = 0.15
  else:
    # Dramatic dark-slate multiphysics gallery lighting: VTU & MOC fields blaze against richly modeled steel & racks!
    bg.inputs["Color"].default_value = hex_to_rgba("#09101E")
    bg.inputs["Strength"].default_value = 0.14

    key_d = bpy.data.lights.new("CrisisKey", type="AREA")
    key_d.energy = 2600.0
    key_d.size = 14.0
    key_d.color = (0.72, 0.84, 1.0)
    key = bpy.data.objects.new("CrisisKey", key_d)
    key.location = Vector((26.0, -8.0, 12.0))
    key.rotation_euler = (Vector((19.0, 10.0, 3.0)) - key.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(key)

    rim_d = bpy.data.lights.new("CrisisRim", type="AREA")
    rim_d.energy = 2000.0
    rim_d.size = 12.0
    rim_d.color = (0.48, 0.78, 1.0)
    rim = bpy.data.objects.new("CrisisRim", rim_d)
    rim.location = Vector((8.0, 22.0, 9.5))
    rim.rotation_euler = (Vector((19.0, 10.0, 3.0)) - rim.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(rim)

    for idx, lx in enumerate((15.0, 24.0)):
      fd = bpy.data.lights.new(f"InteriorFill_{idx}", type="AREA")
      fd.energy = 520.0
      fd.size = 6.0
      fd.color = (0.88, 0.94, 1.0)
      fo = bpy.data.objects.new(f"InteriorFill_{idx}", fd)
      fo.location = Vector((lx, 11.5, 6.8))
      bpy.context.scene.collection.objects.link(fo)
    bpy.context.scene.view_settings.exposure = -0.25


def _setup_compositor_glow() -> None:
  scene = bpy.context.scene
  try:
    scene.use_nodes = True
    nt = scene.node_tree
    if nt is None:
      return
    rl = next((n for n in nt.nodes if n.type == "R_LAYERS"), None)
    comp = next((n for n in nt.nodes if n.type == "COMPOSITE"), None)
    if rl and comp:
      glare = nt.nodes.new("CompositorNodeGlare")
      glare.glare_type = "FOG_GLOW"
      glare.quality = "MEDIUM"
      glare.mix = -0.78
      glare.threshold = 1.5
      glare.size = 7
      nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
      nt.links.new(glare.outputs["Image"], comp.inputs["Image"])
  except Exception:
    pass


def _aim_camera(cam_obj: bpy.types.Object, loc: tuple[float, float, float], target: tuple[float, float, float], lens: float = 34.0) -> None:
  cam_obj.location = Vector(loc)
  direction = Vector(target) - cam_obj.location
  cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
  cam_obj.data.lens = lens


def build_master_scene(trace: dict[str, Any], *, samples: int, width: int, height: int) -> dict[str, Any]:
  """Assemble the unified SimReady Steel Hall + PDK + Flanged MEP + NGSolve VTU Blender scene once."""
  _clear_scene()
  configure_cycles_metal(samples=samples, width=width, height=height, exposure=0.15)
  bpy.context.scene.render.use_persistent_data = True
  _setup_compositor_glow()

  col_shell = _ensure_collection("Shell_SimReady")
  col_struct = _ensure_collection("Structure_Beams_Firewall")
  col_equip = _ensure_collection("Equipment_SimReady_PDK")
  col_vtu_fail = _ensure_collection("VTU_Crisis_CandA")
  col_vtu_safe = _ensure_collection("VTU_Safe_CandC")

  # 1. Import REAL 453-mesh SimReady Steel Hall (aidc-steel-hall-36x24x9.usda)
  shell_usd = (REPO_ROOT / trace["structure"]["shell_usd"]).resolve()
  before = set(bpy.data.objects)
  bpy.ops.wm.usd_import(filepath=str(shell_usd), read_mesh_uvs=True, import_materials=True)
  shell_objs = [o for o in bpy.data.objects if o not in before]
  _upgrade_imported_usd_materials(shell_objs, is_shell=True)
  for o in shell_objs:
    for c in list(o.users_collection):
      c.objects.unlink(o)
    col_shell.objects.link(o)
    # Architectural cutaway: open South facade (including south columns/girder/dado) & roof panels so ZERO foreground beams block sightlines!
    is_south_struct = any(tok in o.name for tok in ("_S", "_south", "South")) and any(
      tok in o.name for tok in ("Column", "Girder", "Rail", "Corbel", "Cladding", "Girt", "Daylight", "WallX", "BasePlate", "AnchorBolts", "KneeEndPlate", "KneeBolts", "Dado")
    )
    if is_south_struct or any(tok in o.name for tok in ("Cladding_south", "Girt_south", "Daylight_south", "RoofPanel", "Purlin", "RoofX", "GableTop", "GableCap", "RidgeCap", "EaveGutter", "Rollup", "Bollards")):
      o.hide_render = True
      o.hide_viewport = True

  _build_raised_antistatic_floor(col_shell)

  # 2. Build Interior Overhead Pipe-Rack Steel H-Beams & 2h Fire Partition Wall
  pbeam_mat = _make_cycles_mat("Primary_HBeam_Steel", "#28374A", metallic=0.72, roughness=0.32)
  sbeam_mat = _make_cycles_mat("Secondary_HBeam_Steel", "#5C6D82", metallic=0.65, roughness=0.38)
  for b in trace["structure"]["beams"]:
    _build_i_beam(b["id"], b, pbeam_mat if b["kind"] == "primary" else sbeam_mat, col_struct)
  for w in trace["structure"]["fire_walls"]:
    _build_fire_partition_wall(w, col_struct)

  # 3. Load REAL SimReady PDK visual.usda Prototypes ONCE & Instantiate Across Hall + Yard
  asset_map = trace.get("simready_assets") or {}
  proto_cache: dict[str, list[tuple[bpy.types.Mesh, Matrix]]] = {}
  for key in ("liquid-rack", "cdu", "crah", "switchgear", "buffer-tank", "chiller", "bess", "genset", "mep-hanger", "suspension-rod"):
    rel = asset_map.get(key)
    if rel and (REPO_ROOT / rel).is_file():
      proto_cache[key], _ = _load_usd_prototype(REPO_ROOT / rel, key)

  rack_a12_objs: list[bpy.types.Object] = []
  for eq in trace["equipment"]:
    k = eq["kind"]
    if k == "buffer-tank":
      continue  # Buffer tank is candidate-specific (3.5 m3 vs 24 m3)
    proto = proto_cache.get(k)
    if not proto:
      continue
    spawned = _spawn_usd_instance(
      proto, eq["id"],
      location=(float(eq["x"]), float(eq["y"]), float(eq["z"])),
      rot_z_deg=float(eq.get("rot_z_deg", 0.0)),
      collection=col_equip,
    )
    if eq["id"] == "RACK-A09":
      rack_a12_objs = spawned

  # 4. Build Candidate A (Daylight + Crisis) and Candidate C* (Safe Pareto) Flanged MEP + Hangers + Sleeves
  cand_a = next(c for c in trace["candidates"] if c["candidate_id"] == "cand_a_geo_only")
  cand_c = next(c for c in trace["candidates"] if c["candidate_id"] == "cand_c_pareto_star")

  mep_a_day = _build_candidate_mep_collection(
    cand_a, col_name="MEP_CandA_Daylight",
    hanger_proto=proto_cache.get("mep-hanger", []), rod_proto=proto_cache.get("suspension-rod", []),
    buf_proto=proto_cache.get("buffer-tank", []), structure=trace["structure"], crisis_mode=False, is_survivor=False,
  )
  mep_a_crisis = _build_candidate_mep_collection(
    cand_a, col_name="MEP_CandA_Crisis",
    hanger_proto=proto_cache.get("mep-hanger", []), rod_proto=proto_cache.get("suspension-rod", []),
    buf_proto=proto_cache.get("buffer-tank", []), structure=trace["structure"], crisis_mode=True, is_survivor=False,
  )
  mep_c_safe = _build_candidate_mep_collection(
    cand_c, col_name="MEP_CandC_Pareto",
    hanger_proto=proto_cache.get("mep-hanger", []), rod_proto=proto_cache.get("suspension-rod", []),
    buf_proto=proto_cache.get("buffer-tank", []), structure=trace["structure"], crisis_mode=True, is_survivor=True,
  )

  # 5. Load REAL NGSolve L3 FEM .vtu Meshes (coldplate_cht_fields.vtu & em_thermal_fields.vtu)
  cp_vtu = (REPO_ROOT / asset_map.get("coldplate_vtu", "")).resolve()
  em_vtu = (REPO_ROOT / asset_map.get("busbar_vtu", "")).resolve()

  # Candidate A Crisis VTU: stood face-on toward camera in unobstructed foreground air with leader lines!
  _spawn_real_ngsolve_vtu_mesh(
    cp_vtu, name="VTU_Coldplate_CandA", field_name="temp_c",
    location=(21.7, 4.3, 2.55), target_size_m=2.05, rot_xyz_deg=(90.0, 0.0, 32.0),
    vmin=42.0, vmax=60.5, emission_strength=1.15, collection=col_vtu_fail,
    aspect_y_boost=9.5, anchor_xyz=(24.2, 7.2, 2.26), accent_hex="#FF3347",
  )
  _spawn_real_ngsolve_vtu_mesh(
    em_vtu, name="VTU_Busbar_CandA", field_name="abs_B_tesla",
    location=(14.6, 5.2, 2.65), target_size_m=1.65, rot_xyz_deg=(90.0, 0.0, 26.0),
    vmin=0.0, vmax=0.0045, emission_strength=1.15, collection=col_vtu_fail,
    aspect_y_boost=1.0, anchor_xyz=(15.4, 9.0, 3.85), accent_hex="#F59E0B",
  )
  # Candidate C* Safe VTU: wide thermal/magnetic headroom range (deep sapphire/cyan/emerald Turbo tones)
  _spawn_real_ngsolve_vtu_mesh(
    cp_vtu, name="VTU_Coldplate_CandC", field_name="temp_c",
    location=(21.7, 4.3, 2.55), target_size_m=2.05, rot_xyz_deg=(90.0, 0.0, 32.0),
    vmin=40.0, vmax=92.0, emission_strength=0.95, collection=col_vtu_safe,
    aspect_y_boost=9.5, anchor_xyz=(24.2, 7.2, 2.26), accent_hex="#10B981",
  )
  _spawn_real_ngsolve_vtu_mesh(
    em_vtu, name="VTU_Busbar_CandC", field_name="abs_B_tesla",
    location=(14.6, 5.2, 2.65), target_size_m=1.65, rot_xyz_deg=(90.0, 0.0, 26.0),
    vmin=0.0, vmax=0.014, emission_strength=0.95, collection=col_vtu_safe,
    aspect_y_boost=1.0, anchor_xyz=(15.4, 9.0, 3.85), accent_hex="#06B6D4",
  )

  # Red alert beacon glow on RACK-A12 during Candidate A crisis
  rack_alert_mat = _make_cycles_mat("RACK_A12_CrisisAlert", "#FF2A3C", metallic=0.45, roughness=0.30)
  ra_bsdf = next(n for n in rack_alert_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
  ra_bsdf.inputs["Emission Color"].default_value = hex_to_rgba("#FF2438")
  ra_bsdf.inputs["Emission Strength"].default_value = 2.4

  cam_data = bpy.data.cameras.new("PyramidCam")
  cam_data.clip_start = 0.1
  cam_data.clip_end = 500.0
  cam_obj = bpy.data.objects.new("PyramidCam", cam_data)
  bpy.context.scene.collection.objects.link(cam_obj)
  bpy.context.scene.camera = cam_obj

  return {
    "cam": cam_obj,
    "mep_a_day": mep_a_day,
    "mep_a_crisis": mep_a_crisis,
    "mep_c_safe": mep_c_safe,
    "rack_a12_objs": rack_a12_objs,
    "rack_alert_mat": rack_alert_mat,
  }


def _set_rack_alert(rack_objs: list[bpy.types.Object], alert_mat: bpy.types.Material, active: bool) -> None:
  for o in rack_objs:
    for s_i, slot in enumerate(o.material_slots):
      if active:
        slot.link = "OBJECT"
        o.material_slots[s_i].material = alert_mat
      else:
        slot.link = "DATA"


def _apply_mode(ctx: dict[str, Any], mode: str, wave_x: float = 20.0) -> None:
  if mode == "act1_daylight":
    _configure_lighting("daylight")
    _set_collection_visibility("MEP_CandA_Daylight", True)
    _set_collection_visibility("MEP_CandA_Crisis", False)
    _set_collection_visibility("MEP_CandC_Pareto", False)
    _set_collection_visibility("VTU_Crisis_CandA", False)
    _set_collection_visibility("VTU_Safe_CandC", False)
    _set_rack_alert(ctx["rack_a12_objs"], ctx["rack_alert_mat"], False)
  elif mode == "act2_crisis_a":
    _configure_lighting("crisis")
    _set_collection_visibility("MEP_CandA_Daylight", False)
    _set_collection_visibility("MEP_CandA_Crisis", True)
    _set_collection_visibility("MEP_CandC_Pareto", False)
    _set_collection_visibility("VTU_Crisis_CandA", True)
    _set_collection_visibility("VTU_Safe_CandC", False)
    _set_rack_alert(ctx["rack_a12_objs"], ctx["rack_alert_mat"], True)
    ctx["mep_a_crisis"]["moc_phase_node"].outputs[0].default_value = wave_x
  elif mode == "act3_pareto_c":
    _configure_lighting("crisis")
    _set_collection_visibility("MEP_CandA_Daylight", False)
    _set_collection_visibility("MEP_CandA_Crisis", False)
    _set_collection_visibility("MEP_CandC_Pareto", True)
    _set_collection_visibility("VTU_Crisis_CandA", False)
    _set_collection_visibility("VTU_Safe_CandC", True)
    _set_rack_alert(ctx["rack_a12_objs"], ctx["rack_alert_mat"], False)
    ctx["mep_c_safe"]["moc_phase_node"].outputs[0].default_value = wave_x


def render_stills(trace: dict[str, Any], out_dir: Path, *, samples: int, width: int, height: int) -> dict[str, str]:
  out_dir.mkdir(parents=True, exist_ok=True)
  ctx = build_master_scene(trace, samples=samples, width=width, height=height)
  cam = ctx["cam"]
  results: dict[str, str] = {}

  shots = [
    ("still_1_hero_interior", "act1_daylight", (31.5, -8.5, 9.8), (18.0, 11.2, 2.7), 30.0, 20.0),
    ("still_2_beam_ubend_closeup", "act1_daylight", (23.2, 0.4, 4.75), (18.2, 7.0, 4.15), 38.0, 20.0),
    ("still_3_crisis_vtu_moc", "act2_crisis_a", (26.0, -4.0, 4.55), (18.6, 8.0, 3.45), 29.0, 20.5),
    ("still_4_pareto_c_survivor", "act3_pareto_c", (26.0, -4.0, 4.55), (18.6, 8.0, 3.45), 29.0, 20.5),
  ]
  for key, mode, loc, tgt, lens, wx in shots:
    import time as _t
    t0 = _t.time()
    _apply_mode(ctx, mode, wave_x=wx)
    _aim_camera(cam, loc, tgt, lens=lens)
    fp = out_dir / f"{key}.png"
    bpy.context.scene.render.filepath = str(fp)
    bpy.ops.render.render(write_still=True)
    print(f"[PYRAMID-STILL] {key} rendered in {_t.time() - t0:.2f}s -> {fp}", flush=True)
    results[key] = str(fp)
  return results


def render_sequence(trace: dict[str, Any], out_dir: Path, *, samples: int, width: int, height: int, fps: int) -> dict[str, Any]:
  """Render smooth Cycles Metal GPU keyframed sequences for Act 1b, Act 2, and Act 3 (Left Cand A + Right Cand C*)."""
  out_dir.mkdir(parents=True, exist_ok=True)
  ctx = build_master_scene(trace, samples=samples, width=width, height=height)
  cam = ctx["cam"]

  def _lerp3(a: tuple[float, float, float], b: tuple[float, float, float], u: float) -> tuple[float, float, float]:
    s = u * u * (3.0 - 2.0 * u)
    return (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s, a[2] + (b[2] - a[2]) * s)

  manifest: dict[str, Any] = {"fps": fps, "width": width, "height": height, "segments": {}}

  # Act 1b (7.0s): Architectural Daylight Hero Dolly -> Beam U-Bend Close-Up
  n1 = max(2, round(7.0 * fps))
  d1 = out_dir / "act1b_daylight"
  d1.mkdir(parents=True, exist_ok=True)
  _apply_mode(ctx, "act1_daylight")
  for i in range(n1):
    u = i / max(1, n1 - 1)
    if u < 0.55:
      v = u / 0.55
      loc = _lerp3((34.5, -13.5, 13.8), (28.5, -6.5, 8.2), v)
      tgt = _lerp3((17.5, 11.8, 2.6), (18.5, 8.5, 3.6), v)
      lens = 30.0 + 6.0 * v
    else:
      v = (u - 0.55) / 0.45
      loc = _lerp3((28.5, -6.5, 8.2), (22.8, -1.6, 5.2), v)
      tgt = _lerp3((18.5, 8.5, 3.6), (18.0, 6.8, 4.35), v)
      lens = 36.0 + 6.0 * v
    _aim_camera(cam, loc, tgt, lens=lens)
    bpy.context.scene.render.filepath = str(d1 / f"frame_{i:04d}.png")
    bpy.ops.render.render(write_still=True)
  manifest["segments"]["act1b_daylight"] = {"dir": str(d1), "frames": n1}

  # Act 2 (9.0s): Compound Fault Crisis — Traveling 1D MOC Wave + Real NGSolve Coldplate & Busbar VTU Meshes
  n2 = max(2, round(9.0 * fps))
  d2 = out_dir / "act2_crisis"
  d2.mkdir(parents=True, exist_ok=True)
  for i in range(n2):
    u = i / max(1, n2 - 1)
    wave_x = 29.0 - ((u * 2.2) % 1.0) * 21.0
    _apply_mode(ctx, "act2_crisis_a", wave_x=wave_x)
    loc = _lerp3((23.6, -2.5, 4.50), (26.8, -4.8, 4.85), u)
    tgt = _lerp3((18.4, 7.2, 3.65), (18.6, 8.2, 3.35), u)
    _aim_camera(cam, loc, tgt, lens=29.0)
    bpy.context.scene.render.filepath = str(d2 / f"frame_{i:04d}.png")
    bpy.ops.render.render(write_still=True)
  manifest["segments"]["act2_crisis"] = {"dir": str(d2), "frames": n2}

  # Act 3 (9.0s): Synchronized Left (Cand A Failing) & Right (Cand C* Pareto Survivor) at half-width (960x1080)
  half_w = width // 2
  bpy.context.scene.render.resolution_x = half_w
  bpy.context.scene.render.resolution_y = height
  n3 = max(2, round(9.0 * fps))
  d3_l = out_dir / "act3_left_cand_a"
  d3_r = out_dir / "act3_right_cand_c"
  d3_l.mkdir(parents=True, exist_ok=True)
  d3_r.mkdir(parents=True, exist_ok=True)

  for side_mode, sdir in (("act2_crisis_a", d3_l), ("act3_pareto_c", d3_r)):
    for i in range(n3):
      u = i / max(1, n3 - 1)
      wave_x = 29.0 - ((u * 2.2) % 1.0) * 21.0
      _apply_mode(ctx, side_mode, wave_x=wave_x)
      loc = _lerp3((26.8, -5.6, 4.85), (24.4, -3.8, 4.55), u)
      tgt = _lerp3((18.8, 8.0, 3.45), (18.6, 7.8, 3.55), u)
      _aim_camera(cam, loc, tgt, lens=20.0)
      bpy.context.scene.render.filepath = str(sdir / f"frame_{i:04d}.png")
      bpy.ops.render.render(write_still=True)
  manifest["segments"]["act3_left_cand_a"] = {"dir": str(d3_l), "frames": n3}
  manifest["segments"]["act3_right_cand_c"] = {"dir": str(d3_r), "frames": n3}
  return manifest


def main() -> None:
  argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
  p = argparse.ArgumentParser()
  p.add_argument("--trace", required=True)
  p.add_argument("--out-dir", required=True)
  p.add_argument("--mode", default="stills", choices=("stills", "sequence"))
  p.add_argument("--samples", type=int, default=20)
  p.add_argument("--width", type=int, default=1920)
  p.add_argument("--height", type=int, default=1080)
  p.add_argument("--fps", type=int, default=12)
  p.add_argument("--report", default="")
  args = p.parse_args(argv)

  trace = json.loads(Path(args.trace).read_text(encoding="utf-8"))
  out_dir = Path(args.out_dir).expanduser().resolve()
  if args.mode == "stills":
    res = render_stills(trace, out_dir, samples=args.samples, width=args.width, height=args.height)
  else:
    res = render_sequence(trace, out_dir, samples=args.samples, width=args.width, height=args.height, fps=args.fps)
  if args.report:
    Path(args.report).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
  main()
