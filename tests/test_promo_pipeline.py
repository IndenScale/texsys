"""Tests for parametric OpenSCAD PDK models, Cycles promo manifest, and compiler."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import re

from texsys_showcase.promo_renderer import build_colossus2_promo_spec

REPO_ROOT = Path(__file__).resolve().parents[1]
PDK_MODULES = REPO_ROOT / "packages" / "aidc-vendor-pdk" / "src" / "library" / "modules"
CAD_LIB = REPO_ROOT / "packages" / "aidc-vendor-pdk" / "cad" / "lib"


def _load_compiler_module():
  spec = importlib.util.spec_from_file_location(
    "compile_scad_pdk",
    REPO_ROOT / "packages" / "aidc-vendor-pdk" / "tools" / "compile_scad_pdk.py",
  )
  assert spec is not None and spec.loader is not None
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


def test_shared_openscad_cad_library_files_exist() -> None:
  for name in (
    "aidc_cad_primitives.scad",
    "supermicro_4u_hgx_base.scad",
    "nvidia_nvl72_base.scad",
  ):
    p = CAD_LIB / name
    assert p.is_file(), f"Missing shared OpenSCAD library: {p}"
    assert len(p.read_text(encoding="utf-8")) > 200


def test_all_13_pdk_scad_models_declare_valid_parts_and_includes() -> None:
  compiler = _load_compiler_module()
  assert len(compiler.MODULE_PARTS) == 13
  for slug, parts in compiler.MODULE_PARTS.items():
    scad = PDK_MODULES / slug / "assets" / "model.scad"
    assert scad.is_file(), f"Missing model.scad for {slug}"
    text = scad.read_text(encoding="utf-8")
    assert "PART =" in text, f"{slug}/assets/model.scad must parameterize PART"
    includes = re.findall(r'(?:include|use)\s*<([^>]+)>', text)
    assert includes, f"{slug}/assets/model.scad should reuse shared CAD primitives"
    for rel in includes:
      resolved = (scad.parent / rel).resolve()
      assert resolved.is_file(), f"Broken OpenSCAD include in {slug}: {rel} -> {resolved}"
    for p in parts:
      assert p in compiler.MATERIAL_DEFS, f"Unknown PBR material key {p} in {slug}"


def test_colossus2_promo_spec_separates_hero_pbr_and_white_model_counts() -> None:
  spec = build_colossus2_promo_spec(REPO_ROOT)
  assert spec["style_contract"] == "hero-pbr-over-white-model-clay"
  meta = spec["meta"]
  assert meta["chillers"] == 112
  assert meta["megapacks"] == 68
  assert meta["solar_turbines"] == 6
  assert meta["cat_gensets"] == 8
  assert meta["cooling_cells"] == 72
  assert meta["sector_b_racks"] == 64
  assert meta["sector_b_cdus"] == 6
  assert meta["sector_b_crahs"] >= 12
  assert len(spec["sector_b_pipes"]) >= 10
