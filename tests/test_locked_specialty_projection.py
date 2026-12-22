"""Verify the power and thermal projections without modifying the baseline design book."""

from __future__ import annotations

import json
from pathlib import Path
import runpy
import shutil
import subprocess

import pytest

from texsys.dependencies import lock_project

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "examples/colossus2-aidc-industrial"


@pytest.mark.integration
def test_locked_specialty_projection_rejects_changed_or_skipped_fields(tmp_path: Path) -> None:
  root = tmp_path / EXAMPLE.name
  for part in ("tools", "src", "assets"):
    shutil.copytree(EXAMPLE / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
  manifest = (EXAMPLE / "texsys.toml").read_text().replace("../../packages/", f"{REPO}/packages/")
  (root / "texsys.toml").write_text(manifest)
  reference = lock_project(EXAMPLE, check=True)
  snapshot = lock_project(root)
  assert [(p.name, p.version, p.digest) for p in snapshot.packages] == [(p.name, p.version, p.digest) for p in reference.packages]
  command = ["uv", "run", "--locked", "python", str(root / "tools/build_colossus2_industrial.py")]
  built = subprocess.run(command, cwd=REPO, capture_output=True, text=True, check=True)
  assert json.loads(built.stdout)["status"] == "pass"

  preview = runpy.run_path(str(root / "tools/build_preview_site.py"))["build_preview_data"]
  projected = preview()
  assert projected["physics"]["thermal"]["l3_cfd_status"] == "indeterminate"
  power_book = next(b["content"] for b in projected["design_books"] if b["filename"].startswith("05-"))
  assert "72 kW / 50 V DC" in power_book and "ocp-mt-diablo-power-rack-800vdc" in power_book
  assert "72kW 800V" not in power_book

  field = root / "build/power/em_thermal_fields.vtu"
  field.write_bytes(b"stale field from another engineering run")
  with pytest.raises(ValueError, match="Changed preview artifact: power/em_thermal_fields_vtu"):
    preview()

  skipped = subprocess.run([*command, "--no-l3-fem"], cwd=REPO, capture_output=True, text=True, check=False)
  assert skipped.returncode != 0
  assert json.loads(skipped.stdout)["status"] == "indeterminate"
  bundle = json.loads((root / "build/signoff/colossus2_multiphysics_signoff.json").read_text())
  assert bundle["domain_assessments"]["electrical_power_em_fem"] == "indeterminate"
  assert bundle["domain_assessments"]["thermal_liquid_coldplate_fem"] == "indeterminate"
  assert "power/em_thermal_fields_vtu" not in bundle["artifact_hashes"]
  assert "thermal/coldplate_vtu" not in bundle["artifact_hashes"]
  with pytest.raises(ValueError, match="requires all nine"):
    preview()
