"""Blender 5.1 Cycles Metal GPU utilities: PDK PBR enrichment, white-model clay, and CAD MEP builders.

Note: Imported directly inside Blender's embedded Python interpreter (keep dependencies
restricted to Blender's built-in ``bpy``/``bmesh``/``mathutils`` and Python stdlib).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector


def hex_to_rgba(hex_str: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
  h = hex_str.lstrip("#")
  r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

  def _s2l(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

  return (_s2l(r), _s2l(g), _s2l(b), alpha)


def configure_cycles_metal(
  *,
  samples: int = 48,
  width: int = 1920,
  height: int = 1080,
  look: str = "Medium High Contrast",
  exposure: float = 0.0,
  max_bounces: int = 6,
) -> None:
  """Configure Cycles Metal GPU + AgX + OpenImageDenoise on Apple Silicon."""
  scene = bpy.context.scene
  scene.render.engine = "CYCLES"
  prefs = bpy.context.preferences.addons["cycles"].preferences
  try:
    prefs.compute_device_type = "METAL"
    prefs.refresh_devices()
    has_gpu = False
    for dev in prefs.devices:
      use = dev.type == "METAL"
      dev.use = use
      if use:
        has_gpu = True
    scene.cycles.device = "GPU" if has_gpu else "CPU"
  except Exception:
    scene.cycles.device = "CPU"

  scene.cycles.samples = samples
  scene.cycles.use_adaptive_sampling = True
  scene.cycles.adaptive_threshold = 0.025
  scene.cycles.use_denoising = True
  scene.cycles.denoiser = "OPENIMAGEDENOISE"
  scene.cycles.max_bounces = max_bounces
  scene.cycles.diffuse_bounces = min(3, max_bounces)
  scene.cycles.glossy_bounces = min(4, max_bounces)
  scene.cycles.transmission_bounces = min(4, max_bounces)
  scene.cycles.transparent_max_bounces = 6

  scene.render.resolution_x = width
  scene.render.resolution_y = height
  scene.render.resolution_percentage = 100
  scene.render.image_settings.file_format = "PNG"
  scene.render.image_settings.color_mode = "RGBA"

  try:
    scene.view_settings.view_transform = "AgX"
  except Exception:
    pass
  try:
    scene.view_settings.look = look
  except Exception:
    pass
  scene.view_settings.exposure = exposure


def _get_bsdf(mat: Any) -> Any:
  return next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)


def _wire_ao_roughness_bump(
  mat: Any,
  base_rgba: tuple[float, float, float, float],
  *,
  ao_dark_factor: float = 0.48,
  ao_dist: float = 0.18,
  noise_scale: float = 48.0,
  rough_lo: float = 0.30,
  rough_hi: float = 0.44,
  bump_dist: float = 0.0012,
  metallic: float = 0.0,
  coat_weight: float = 0.0,
  coat_roughness: float = 0.12,
  anisotropic: float = 0.0,
) -> None:
  nt = mat.node_tree
  nt.nodes.clear()
  out = nt.nodes.new("ShaderNodeOutputMaterial")
  bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
  nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

  bsdf.inputs["Metallic"].default_value = metallic
  if "Coat Weight" in bsdf.inputs:
    bsdf.inputs["Coat Weight"].default_value = coat_weight
  if "Coat Roughness" in bsdf.inputs:
    bsdf.inputs["Coat Roughness"].default_value = coat_roughness
  if "Anisotropic" in bsdf.inputs:
    bsdf.inputs["Anisotropic"].default_value = anisotropic

  tex_coord = nt.nodes.new("ShaderNodeTexCoord")
  noise = nt.nodes.new("ShaderNodeTexNoise")
  noise.inputs["Scale"].default_value = noise_scale
  noise.inputs["Detail"].default_value = 6.0
  noise.inputs["Roughness"].default_value = 0.6
  nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])

  # Cavity AO dirt darkening so edges and louvers pop with crisp architectural depth
  ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
  ao.samples = 8
  ao.inputs["Distance"].default_value = ao_dist
  ao.inputs["Color"].default_value = base_rgba
  dark_col = (
    base_rgba[0] * ao_dark_factor,
    base_rgba[1] * ao_dark_factor,
    base_rgba[2] * ao_dark_factor,
    1.0,
  )
  mix = nt.nodes.new("ShaderNodeMix")
  mix.data_type = "RGBA"
  mix.inputs[6].default_value = dark_col
  mix.inputs[7].default_value = base_rgba
  nt.links.new(ao.outputs["AO"], mix.inputs[0])
  nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])

  # Subtle procedural micro-roughness breakup
  rmap = nt.nodes.new("ShaderNodeMapRange")
  rmap.inputs["From Min"].default_value = 0.25
  rmap.inputs["From Max"].default_value = 0.75
  rmap.inputs["To Min"].default_value = rough_lo
  rmap.inputs["To Max"].default_value = rough_hi
  nt.links.new(noise.outputs["Fac"], rmap.inputs["Value"])
  nt.links.new(rmap.outputs["Result"], bsdf.inputs["Roughness"])

  if bump_dist > 0.0:
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.35
    bump.inputs["Distance"].default_value = bump_dist
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])


def make_white_model_clay_material(
  name: str = "arch_white_clay",
  *,
  hex_color: str = "#ECEAE4",
  rough_lo: float = 0.80,
  rough_hi: float = 0.90,
  ao_dist: float = 1.4,
  ao_dark_factor: float = 0.64,
  metallic: float = 0.0,
  bump_dist: float = 0.0025,
) -> Any:
  """Warm matte architectural alabaster clay material with cavity AO darkening."""
  if name in bpy.data.materials:
    return bpy.data.materials[name]
  mat = bpy.data.materials.new(name=name)
  mat.use_nodes = True
  _wire_ao_roughness_bump(
    mat,
    hex_to_rgba(hex_color),
    ao_dark_factor=ao_dark_factor,
    ao_dist=ao_dist,
    noise_scale=22.0,
    rough_lo=rough_lo,
    rough_hi=rough_hi,
    bump_dist=bump_dist,
    metallic=metallic,
  )
  return mat


def make_simple_pbr_material(
  name: str,
  hex_color: str,
  *,
  metallic: float = 0.5,
  rough_lo: float = 0.28,
  rough_hi: float = 0.42,
  coat_weight: float = 0.0,
  ao_dist: float = 0.35,
  bump_dist: float = 0.001,
) -> Any:
  if name in bpy.data.materials:
    return bpy.data.materials[name]
  mat = bpy.data.materials.new(name=name)
  mat.use_nodes = True
  _wire_ao_roughness_bump(
    mat,
    hex_to_rgba(hex_color),
    ao_dark_factor=0.55,
    ao_dist=ao_dist,
    noise_scale=36.0,
    rough_lo=rough_lo,
    rough_hi=rough_hi,
    bump_dist=bump_dist,
    metallic=metallic,
    coat_weight=coat_weight,
  )
  return mat


def make_glass_material(name: str = "arch_frosted_glass", *, tint_hex: str = "#D7E6F0", rough: float = 0.14) -> Any:
  if name in bpy.data.materials:
    return bpy.data.materials[name]
  mat = bpy.data.materials.new(name=name)
  mat.use_nodes = True
  bsdf = _get_bsdf(mat)
  bsdf.inputs["Base Color"].default_value = hex_to_rgba(tint_hex)
  bsdf.inputs["Metallic"].default_value = 0.0
  bsdf.inputs["Roughness"].default_value = rough
  bsdf.inputs["IOR"].default_value = 1.50
  if "Transmission Weight" in bsdf.inputs:
    bsdf.inputs["Transmission Weight"].default_value = 0.88
  return mat


_PDK_SHADER_RECIPES: dict[str, dict[str, Any]] = {
  "pdk_chassis": {"hex": "#1F242D", "metallic": 0.72, "rough": (0.30, 0.42), "ao": 0.16, "coat": 0.10, "scale": 55.0, "bump": 0.0008},
  "pdk_chassis_slate": {"hex": "#353D49", "metallic": 0.45, "rough": (0.38, 0.50), "ao": 0.20, "coat": 0.05, "scale": 42.0, "bump": 0.0010},
  "pdk_stainless": {"hex": "#C7CFD7", "metallic": 0.94, "rough": (0.18, 0.28), "ao": 0.16, "aniso": 0.48, "scale": 95.0, "bump": 0.0004},
  "pdk_white_coat": {"hex": "#EDEFF3", "metallic": 0.06, "rough": (0.24, 0.34), "ao": 0.22, "coat": 0.32, "scale": 60.0, "bump": 0.0006},
  "pdk_yellow_cat": {"hex": "#D49818", "metallic": 0.14, "rough": (0.26, 0.36), "ao": 0.25, "coat": 0.38, "scale": 50.0, "bump": 0.0007},
  "pdk_yellow_solar": {"hex": "#C48C1B", "metallic": 0.20, "rough": (0.28, 0.38), "ao": 0.25, "coat": 0.32, "scale": 50.0, "bump": 0.0007},
  "pdk_dark_grille": {"hex": "#14171D", "metallic": 0.65, "rough": (0.50, 0.64), "ao": 0.14, "coat": 0.0, "scale": 80.0, "bump": 0.0010},
  "pdk_trim_blue": {"hex": "#2867A8", "metallic": 0.78, "rough": (0.22, 0.32), "ao": 0.12, "coat": 0.15, "scale": 60.0, "bump": 0.0004},
  "pdk_trim_cyan": {"hex": "#118796", "metallic": 0.78, "rough": (0.22, 0.32), "ao": 0.12, "coat": 0.15, "scale": 60.0, "bump": 0.0004},
  "pdk_trim_amber": {"hex": "#C48018", "metallic": 0.84, "rough": (0.22, 0.30), "ao": 0.12, "coat": 0.18, "scale": 60.0, "bump": 0.0004},
  "pdk_trim_green": {"hex": "#5A9214", "metallic": 0.56, "rough": (0.22, 0.32), "ao": 0.14, "coat": 0.25, "scale": 60.0, "bump": 0.0005},
  "pdk_blue_coolant": {"hex": "#1F68A6", "metallic": 0.64, "rough": (0.22, 0.32), "ao": 0.15, "coat": 0.20, "scale": 50.0, "bump": 0.0005},
  "pdk_red_coolant": {"hex": "#A42626", "metallic": 0.64, "rough": (0.22, 0.32), "ao": 0.15, "coat": 0.20, "scale": 50.0, "bump": 0.0005},
  "pdk_orange_hv": {"hex": "#C45014", "metallic": 0.26, "rough": (0.28, 0.38), "ao": 0.20, "coat": 0.28, "scale": 50.0, "bump": 0.0006},
  "pdk_copper": {"hex": "#BA6F3C", "metallic": 0.96, "rough": (0.16, 0.25), "ao": 0.14, "aniso": 0.35, "scale": 75.0, "bump": 0.0003},
  "pdk_glass_hmi": {"hex": "#0B1622", "metallic": 0.05, "rough": (0.04, 0.08), "ao": 0.08, "coat": 0.85, "scale": 10.0, "bump": 0.0},
  "pdk_concrete": {"hex": "#C7C4BC", "metallic": 0.0, "rough": (0.82, 0.92), "ao": 0.35, "coat": 0.0, "scale": 26.0, "bump": 0.0030},
  "pdk_rubber": {"hex": "#181A1E", "metallic": 0.0, "rough": (0.76, 0.88), "ao": 0.22, "coat": 0.0, "scale": 60.0, "bump": 0.0020},
}


def upgrade_pdk_materials() -> None:
  """Enrich imported GLB scalar materials with procedural AO cavity darkening, metal grain & bump."""
  for mat in bpy.data.materials:
    base_name = mat.name.split(".")[0]
    recipe = _PDK_SHADER_RECIPES.get(base_name)
    if not recipe:
      continue
    mat.use_nodes = True
    _wire_ao_roughness_bump(
      mat,
      hex_to_rgba(recipe["hex"]),
      ao_dark_factor=0.45,
      ao_dist=float(recipe["ao"]),
      noise_scale=float(recipe["scale"]),
      rough_lo=float(recipe["rough"][0]),
      rough_hi=float(recipe["rough"][1]),
      bump_dist=float(recipe["bump"]),
      metallic=float(recipe["metallic"]),
      coat_weight=float(recipe.get("coat", 0.0)),
      anisotropic=float(recipe.get("aniso", 0.0)),
    )
    if base_name == "pdk_glass_hmi":
      bsdf = _get_bsdf(mat)
      if bsdf and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = hex_to_rgba("#1E5B88")
        bsdf.inputs["Emission Strength"].default_value = 0.25


def load_pdk_glb_prototype(
  glb_path: Path | str,
  slug: str,
  *,
  collection: Any = None,
) -> list[tuple[Any, Matrix]]:
  """Import a compiled PDK GLB once into an off-screen prototype list ``[(mesh_data, rel_mat)]``."""
  before = set(bpy.data.objects)
  bpy.ops.import_scene.gltf(filepath=str(glb_path))
  imported = [o for o in bpy.data.objects if o not in before]
  upgrade_pdk_materials()

  proto_parts: list[tuple[Any, Matrix]] = []
  # Ensure local origin rests at min corner (Z=0, centered or min X/Y per GLB export)
  for obj in imported:
    if obj.type == "MESH":
      bpy.context.view_layer.update()
      mat_world = obj.matrix_world.copy()
      mesh_data = obj.data
      mesh_data.name = f"proto_{slug}_{obj.name}"
      proto_parts.append((mesh_data, mat_world))
  for obj in imported:
    bpy.data.objects.remove(obj, do_unlink=True)
  if collection is not None:
    _ = collection
  return proto_parts


def spawn_pdk_instance(
  proto_parts: list[tuple[Any, Matrix]],
  name_prefix: str,
  *,
  location: tuple[float, float, float] = (0.0, 0.0, 0.0),
  rot_z_deg: float = 0.0,
  scale: float = 1.0,
  collection: Any = None,
  override_material: Any = None,
) -> list[Any]:
  """Instantiate a multi-material PDK prototype sharing mesh data (lightweight VRAM)."""
  col = collection or bpy.context.scene.collection
  xf = (
    Matrix.Translation(Vector(location))
    @ Euler((0.0, 0.0, math.radians(rot_z_deg)), "XYZ").to_matrix().to_4x4()
    @ Matrix.Scale(scale, 4)
  )
  spawned = []
  for idx, (mesh_data, rel_mat) in enumerate(proto_parts):
    obj = bpy.data.objects.new(f"{name_prefix}_{idx}", mesh_data)
    obj.matrix_world = xf @ rel_mat
    if override_material is not None:
      # Object-level material slot override allows both Hero PBR & White-Model Clay from the same CAD mesh!
      for s_idx, slot in enumerate(obj.material_slots):
        slot.link = "OBJECT"
        obj.material_slots[s_idx].material = override_material
    col.objects.link(obj)
    spawned.append(obj)
  return spawned


def build_flanged_elbow_pipe(
  name: str,
  waypoints: list[tuple[float, float, float]],
  *,
  radius: float,
  pipe_mat: Any,
  flange_mat: Any,
  band_mat: Any | None = None,
  bend_radius: float | None = None,
  collection: Any = None,
) -> Any:
  """Create a production-grade MEP pipe with smooth 90-degree swept elbows, ANSI flanges, and collars."""
  col = collection or bpy.context.scene.collection
  pts = [Vector(p) for p in waypoints]
  r_bend = bend_radius if bend_radius is not None else max(radius * 2.1, 0.36)

  curve_data = bpy.data.curves.new(name=f"{name}_curve", type="CURVE")
  curve_data.dimensions = "3D"
  curve_data.resolution_u = 10
  curve_data.bevel_depth = radius
  curve_data.bevel_resolution = 5
  curve_data.use_fill_caps = True

  spline = curve_data.splines.new("POLY")
  fillet_pts: list[Vector] = []
  flange_locs: list[tuple[Vector, Vector]] = []
  band_locs: list[tuple[Vector, Vector]] = []

  if pts:
    fillet_pts.append(pts[0])
  for i in range(1, len(pts) - 1):
    a, b, c = pts[i - 1], pts[i], pts[i + 1]
    v1 = a - b
    v2 = c - b
    l1, l2 = v1.length, v2.length
    if l1 < 1e-4 or l2 < 1e-4:
      continue
    d1, d2 = v1.normalized(), v2.normalized()
    dot = max(-1.0, min(1.0, d1.dot(d2)))
    if abs(dot) < 0.92:
      rb = min(r_bend, l1 * 0.42, l2 * 0.42)
      p_in = b + d1 * rb
      p_out = b + d2 * rb
      flange_locs.append((p_in, -d1))
      flange_locs.append((p_out, d2))
      # 5-point quadratic Bezier fillet curve approximation for silky smooth 90-deg sweep
      for s_idx in range(6):
        t = s_idx / 5.0
        q = (1 - t) ** 2 * p_in + 2 * (1 - t) * t * b + (t ** 2) * p_out
        fillet_pts.append(q)
      if band_mat is not None and l1 > rb * 2.5:
        band_locs.append((a.lerp(p_in, 0.5), -d1))
    else:
      fillet_pts.append(b)
  if len(pts) >= 2:
    fillet_pts.append(pts[-1])

  spline.points.add(max(0, len(fillet_pts) - 1))
  for idx, pt in enumerate(fillet_pts):
    spline.points[idx].co = (pt.x, pt.y, pt.z, 1.0)

  pipe_obj = bpy.data.objects.new(name, curve_data)
  pipe_obj.data.materials.append(pipe_mat)
  col.objects.link(pipe_obj)

  # Build bolted ANSI collar rings + ID color bands in one batched bmesh for speed
  if flange_locs or band_locs:
    bm = bmesh.new()
    bm_band = bmesh.new()
    up = Vector((0.0, 0.0, 1.0))
    for loc, tangent in flange_locs:
      rot = up.rotation_difference(tangent.normalized()).to_matrix().to_4x4()
      bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=18,
        radius1=radius * 1.38,
        radius2=radius * 1.38,
        depth=max(0.05, radius * 0.28),
        matrix=Matrix.Translation(loc) @ rot,
      )
    if band_mat is not None:
      for loc, tangent in band_locs:
        rot = up.rotation_difference(tangent.normalized()).to_matrix().to_4x4()
        bmesh.ops.create_cone(
          bm_band,
          cap_ends=True,
          cap_tris=False,
          segments=18,
          radius1=radius * 1.06,
          radius2=radius * 1.06,
          depth=max(0.28, radius * 1.4),
          matrix=Matrix.Translation(loc) @ rot,
        )
    if len(bm.verts) > 0:
      fm = bpy.data.meshes.new(f"{name}_flanges")
      bm.to_mesh(fm)
      f_obj = bpy.data.objects.new(f"{name}_flanges", fm)
      f_obj.data.materials.append(flange_mat)
      col.objects.link(f_obj)
    bm.free()
    if band_mat is not None and len(bm_band.verts) > 0:
      bm_m = bpy.data.meshes.new(f"{name}_bands")
      bm_band.to_mesh(bm_m)
      b_obj = bpy.data.objects.new(f"{name}_bands", bm_m)
      b_obj.data.materials.append(band_mat)
      col.objects.link(b_obj)
    bm_band.free()

  return pipe_obj
