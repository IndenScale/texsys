"""Compile parametric OpenSCAD PDK models into multi-material PBR GLB assets via Manifold + Blender 5.1."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[3]
MODULES_ROOT = REPO_ROOT / "packages" / "aidc-vendor-pdk" / "src" / "library" / "modules"
DEFAULT_CACHE_DIR = REPO_ROOT / "build" / "cad-cache"

MODULE_PARTS: dict[str, list[str]] = {
  "supermicro-4u-hgx-h100-dlc": ["chassis", "stainless", "dark_grille", "trim_blue", "blue_coolant", "red_coolant"],
  "supermicro-4u-hgx-h200-dlc": ["chassis", "stainless", "dark_grille", "trim_cyan", "blue_coolant", "red_coolant"],
  "supermicro-4u-hgx-b200-dlc": ["chassis", "stainless", "dark_grille", "trim_amber", "blue_coolant", "red_coolant"],
  "supermicro-48u-dlc2-rack": ["chassis", "trim_cyan", "dark_grille", "trim_green", "stainless", "glass_hmi", "blue_coolant", "red_coolant"],
  "nvidia-gb200-nvl72-rack": ["chassis", "dark_grille", "trim_green", "copper", "stainless", "blue_coolant", "red_coolant"],
  "nvidia-gb300-nvl72-rack": ["chassis", "dark_grille", "trim_green", "copper", "stainless", "blue_coolant", "red_coolant"],
  "nvidia-sn5600-switch": ["chassis", "dark_grille", "trim_green", "stainless"],
  "carrier-30xv-500t-air-chiller": ["chassis", "white_coat", "dark_grille", "stainless", "glass_hmi", "blue_coolant", "red_coolant"],
  "tesla-megapack-2xl-bess": ["concrete", "white_coat", "chassis", "dark_grille", "stainless"],
  "solar-smt130-mobile-turbine": ["chassis", "yellow_solar", "stainless", "dark_grille", "orange_hv", "rubber"],
  "cat-3516e-3000kw-genset": ["chassis", "yellow_cat", "dark_grille", "stainless"],
  "vertiv-liebert-cw-300kw-crah": ["chassis", "white_coat", "dark_grille", "stainless", "trim_blue", "glass_hmi", "blue_coolant", "red_coolant"],
  "vertiv-liebert-xdu1350-cdu": ["chassis", "dark_grille", "stainless", "orange_hv", "glass_hmi", "blue_coolant", "red_coolant"],
}

# Desaturated industrial base PBR specs (rgba linearish sRGB floats converted in Blender)
MATERIAL_DEFS: dict[str, dict[str, object]] = {
  "chassis": {"hex": "#1e232b", "metallic": 0.72, "roughness": 0.36},
  "chassis_slate": {"hex": "#363e4a", "metallic": 0.45, "roughness": 0.42},
  "stainless": {"hex": "#c4ccd4", "metallic": 0.92, "roughness": 0.24},
  "white_coat": {"hex": "#eceef2", "metallic": 0.08, "roughness": 0.30},
  "yellow_cat": {"hex": "#d49716", "metallic": 0.16, "roughness": 0.32},
  "yellow_solar": {"hex": "#c48a18", "metallic": 0.20, "roughness": 0.34},
  "dark_grille": {"hex": "#14171c", "metallic": 0.65, "roughness": 0.56},
  "trim_blue": {"hex": "#2866a8", "metallic": 0.78, "roughness": 0.28},
  "trim_cyan": {"hex": "#118796", "metallic": 0.78, "roughness": 0.28},
  "trim_amber": {"hex": "#c48018", "metallic": 0.82, "roughness": 0.26},
  "trim_green": {"hex": "#588f14", "metallic": 0.56, "roughness": 0.28},
  "blue_coolant": {"hex": "#1f68a6", "metallic": 0.64, "roughness": 0.26},
  "red_coolant": {"hex": "#a42626", "metallic": 0.64, "roughness": 0.26},
  "orange_hv": {"hex": "#c45014", "metallic": 0.28, "roughness": 0.34},
  "copper": {"hex": "#b86d3b", "metallic": 0.96, "roughness": 0.22},
  "glass_hmi": {"hex": "#101c28", "metallic": 0.05, "roughness": 0.08},
  "concrete": {"hex": "#c4c1b8", "metallic": 0.0, "roughness": 0.88},
  "rubber": {"hex": "#181a1e", "metallic": 0.0, "roughness": 0.82},
}


def _find_openscad() -> str:
  for cand in (
    shutil.which("openscad"),
    "/opt/homebrew/bin/openscad",
    "/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD",
  ):
    if cand and Path(cand).exists():
      return str(cand)
  raise FileNotFoundError("OpenSCAD CLI not found; install openscad@snapshot.")


def _find_blender() -> str:
  for cand in (shutil.which("blender"), "/opt/homebrew/bin/blender", "/Applications/Blender.app/Contents/MacOS/Blender"):
    if cand and Path(cand).exists():
      return str(cand)
  raise FileNotFoundError("Blender CLI not found.")


def _compile_stl_job(job: tuple[str, Path, str, Path, bool]) -> dict[str, object]:
  openscad_bin, scad_path, part, out_stl, force = job
  if not force and out_stl.is_file() and out_stl.stat().st_mtime >= scad_path.stat().st_mtime:
    return {"part": part, "stl": str(out_stl), "cached": True}
  out_stl.parent.mkdir(parents=True, exist_ok=True)
  cmd = [
    openscad_bin,
    "--backend=Manifold",
    "-D", f'PART="{part}"',
    "-o", str(out_stl),
    str(scad_path),
  ]
  proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120)
  if proc.returncode != 0 or not out_stl.is_file() or out_stl.stat().st_size < 84:
    raise RuntimeError(f"OpenSCAD failed for {scad_path} PART={part}:\n{proc.stderr}\n{proc.stdout}")
  return {"part": part, "stl": str(out_stl), "cached": False}


def compile_scad_catalog(
  *,
  modules_root: Path = MODULES_ROOT,
  cache_dir: Path = DEFAULT_CACHE_DIR,
  slugs: list[str] | None = None,
  force: bool = False,
  max_workers: int = 8,
) -> dict[str, dict[str, object]]:
  """Compile OpenSCAD .scad models per material PART into cached STLs + multi-material PBR GLBs."""
  openscad_bin = _find_openscad()
  blender_bin = _find_blender()
  target_slugs = slugs or list(MODULE_PARTS.keys())

  stl_jobs: list[tuple[str, Path, str, Path, bool]] = []
  manifest_items: list[dict[str, object]] = []
  stl_root = cache_dir / "stl"
  glb_root = cache_dir / "glb"
  glb_root.mkdir(parents=True, exist_ok=True)

  for slug in target_slugs:
    if slug not in MODULE_PARTS:
      raise KeyError(f"Unknown OpenSCAD module slug: {slug}")
    mod_dir = modules_root / slug
    scad_path = mod_dir / "assets" / "model.scad"
    spec_path = mod_dir / "assets" / "specification.json"
    if not scad_path.is_file():
      raise FileNotFoundError(f"Missing OpenSCAD model: {scad_path}")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    parts = MODULE_PARTS[slug]
    part_entries: list[dict[str, str]] = []
    for part in parts:
      out_stl = stl_root / slug / f"{part}.stl"
      stl_jobs.append((openscad_bin, scad_path, part, out_stl, force))
      part_entries.append({"part": part, "stl": str(out_stl)})
    glb_path = glb_root / f"{slug}.glb"
    manifest_items.append({
      "slug": slug,
      "glb": str(glb_path),
      "envelope_m": spec["envelope_m"],
      "parts": part_entries,
    })

  with ThreadPoolExecutor(max_workers=max_workers) as pool:
    list(pool.map(_compile_stl_job, stl_jobs))

  # Single Blender headless batch merges each module's STLs into an indexed PBR GLB
  manifest_json = cache_dir / "compile_manifest.json"
  results_json = cache_dir / "compile_results.json"
  manifest_json.write_text(
    json.dumps({"materials": MATERIAL_DEFS, "items": manifest_items}, indent=2),
    encoding="utf-8",
  )

  blender_script = r"""
import json, math, sys
from pathlib import Path
import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1 :]
manifest_path = Path(args[0])
results_path = Path(args[1])
payload = json.loads(manifest_path.read_text())
mat_defs = payload["materials"]

def hex_to_linear(hex_str):
  h = hex_str.lstrip("#")
  r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
  def s2l(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
  return (s2l(r), s2l(g), s2l(b), 1.0)

def get_or_make_mat(part_name):
  mname = f"pdk_{part_name}"
  if mname in bpy.data.materials:
    return bpy.data.materials[mname]
  d = mat_defs[part_name]
  m = bpy.data.materials.new(name=mname)
  m.use_nodes = True
  bsdf = m.node_tree.nodes.get("Principled BSDF")
  bsdf.inputs["Base Color"].default_value = hex_to_linear(d["hex"])
  bsdf.inputs["Metallic"].default_value = float(d["metallic"])
  bsdf.inputs["Roughness"].default_value = float(d["roughness"])
  return m

def clear_scene():
  bpy.ops.wm.read_factory_settings(use_empty=True)

report = {}
for item in payload["items"]:
  clear_scene()
  slug = item["slug"]
  created_objs = []
  bmin = Vector((1e9, 1e9, 1e9))
  bmax = Vector((-1e9, -1e9, -1e9))
  total_tris = 0

  for pe in item["parts"]:
    part_name = pe["part"]
    stl_path = pe["stl"]
    before = set(bpy.data.objects)
    bpy.ops.wm.stl_import(filepath=stl_path, global_scale=0.001, use_scene_unit=False)
    imported = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    mat = get_or_make_mat(part_name)
    for obj in imported:
      obj.name = f"{slug}__{part_name}"
      obj.data.materials.clear()
      obj.data.materials.append(mat)
      # Flat shading preserves razor-crisp CAD edges without ugly smooth interpolation artifacts across low-segment chamfers
      for poly in obj.data.polygons:
        poly.use_smooth = False
      total_tris += len(obj.data.polygons)
      for corner in obj.bound_box:
        wc = obj.matrix_world @ Vector(corner)
        for k in range(3):
          bmin[k] = min(bmin[k], wc[k])
          bmax[k] = max(bmax[k], wc[k])
      created_objs.append(obj)

  glb_path = Path(item["glb"])
  glb_path.parent.mkdir(parents=True, exist_ok=True)
  bpy.ops.export_scene.gltf(
    filepath=str(glb_path),
    export_format="GLB",
    export_apply=True,
    export_materials="EXPORT",
    export_normals=True,
    export_yup=True,
  )
  dims = [round(bmax[k] - bmin[k], 4) for k in range(3)]
  report[slug] = {
    "glb": str(glb_path),
    "bytes": glb_path.stat().st_size,
    "dims_m": dims,
    "spec_envelope_m": item["envelope_m"],
    "min_corner_m": [round(bmin[k], 4) for k in range(3)],
    "polygons": total_tris,
    "parts": len(item["parts"]),
  }

results_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
"""
  script_path = cache_dir / "_blender_stl_to_glb.py"
  script_path.write_text(blender_script, encoding="utf-8")
  proc = subprocess.run(
    [blender_bin, "-b", "--python", str(script_path), "--", str(manifest_json), str(results_json)],
    capture_output=True,
    text=True,
    check=False,
    timeout=240,
  )
  if proc.returncode != 0 or not results_json.is_file():
    raise RuntimeError(f"Blender GLB compilation failed:\n{proc.stderr}\n{proc.stdout}")
  return json.loads(results_json.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description="Compile OpenSCAD PDK modules to PBR GLB.")
  parser.add_argument("--slug", action="append", help="Specific module slug(s) to compile.")
  parser.add_argument("--force", action="store_true", help="Force recompile STLs even if cached.")
  args = parser.parse_args(argv)
  res = compile_scad_catalog(slugs=args.slug, force=args.force)
  for slug, info in res.items():
    print(f"{slug:32s} polys={info['polygons']:7d} size={info['bytes']//1024:4d}KB dims={info['dims_m']} (spec={info['spec_envelope_m']})")
  return 0


if __name__ == "__main__":
  sys.exit(main())
