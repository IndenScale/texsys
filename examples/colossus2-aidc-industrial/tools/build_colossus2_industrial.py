"""One-command industrial build & multi-physics verification pipeline for Colossus 2 AIDC.

Usage:
  uv run --locked python examples/colossus2-aidc-industrial/tools/build_colossus2_industrial.py
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

TOOLS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = TOOLS_DIR.parent
REPO_ROOT = PROJECT_ROOT.parents[1]

if str(TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(TOOLS_DIR))

from colossus2_assembly import generate_colossus2_assembly  # noqa: E402
from colossus2_design_book import generate_design_book  # noqa: E402
from colossus2_exporters import (  # noqa: E402
  export_2d_cad_and_svg,
  export_bom,
  export_ifc4x3,
  export_openusd,
  export_signoff_bundle,
)


def run_pipeline(*, run_l3_fem: bool = True) -> dict:
  from texsys.packages import project_packages

  project_packages(PROJECT_ROOT)
  from colossus2_multiphysics import run_colossus2_multiphysics

  t0 = time.perf_counter()
  manifest = json.loads((PROJECT_ROOT / "src" / "colossus2_manifest.json").read_text(encoding="utf-8"))
  build_dir = PROJECT_ROOT / "build"
  build_dir.mkdir(parents=True, exist_ok=True)

  # 1. Generate 13,000+ component SSOT assembly & 3D spatial clash audit
  assembly = generate_colossus2_assembly(manifest)

  # 2. Run all 7 real TexSys multi-physics solver suites + negative counterexample gate
  multiphysics = run_colossus2_multiphysics(
    PROJECT_ROOT,
    REPO_ROOT,
    assembly,
    run_l3_fem=run_l3_fem,
  )

  # 3. Export BOM (JSON/CSV/MD), OpenUSD, IFC4X3, 2D DXF + SVG
  bom_paths = export_bom(assembly, build_dir)
  usd_path = export_openusd(assembly, build_dir)
  ifc_path = export_ifc4x3(assembly, build_dir)
  cad_paths = export_2d_cad_and_svg(assembly, build_dir)

  artifacts = {
    **bom_paths,
    "openusd": usd_path,
    "ifc4x3": ifc_path,
    **cad_paths,
  }

  # 4. Generate 6-Discipline Engineering Design Book (00-Overview + 01..06 Volumes)
  book_paths = generate_design_book(PROJECT_ROOT, manifest, assembly, multiphysics, artifacts)
  artifacts.update(book_paths)

  # 5. Write immutable SHA-256 signoff attestation bundle
  signoff_path = export_signoff_bundle(PROJECT_ROOT, assembly, multiphysics, artifacts)
  artifacts["signoff_bundle"] = signoff_path

  elapsed_s = round(time.perf_counter() - t0, 2)
  return {
    "status": multiphysics["overall_status"],
    "elapsed_s": elapsed_s,
    "total_components": assembly["total_components"],
    "total_mass_tonnes": assembly["total_mass_tonnes"],
    "hard_clash_count": assembly["spatial_audit"]["hard_clash_count"],
    "domain_statuses": multiphysics["domain_statuses"],
    "artifacts": artifacts,
  }


def main() -> int:
  parser = argparse.ArgumentParser(description="Build Colossus 2 Industrial 10k+ Component AIDC Twin & Design Book")
  parser.add_argument("--no-l3-fem", action="store_true", help="Skip NGSolve L3 FEM solvers for fast iteration")
  args = parser.parse_args()

  result = run_pipeline(run_l3_fem=not args.no_l3_fem)
  print(json.dumps(result, indent=2, ensure_ascii=False))
  return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
  raise SystemExit(main())
