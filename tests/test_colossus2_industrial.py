"""End-to-end positive, negative, and deliverable-integrity regression tests for Colossus 2 Industrial AIDC."""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path
import sys

import ezdxf
import ifcopenshell
from pxr import Usd
import pytest

from texsys_fire_protection.fire_lightning_domain import evaluate_gas_suppression
from texsys_hvac.thermal_domain import evaluate_thermal_project

REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = REPO_ROOT / "examples" / "colossus2-aidc-industrial"
TOOLS_DIR = PROJECT_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(TOOLS_DIR))

from colossus2_assembly import DISCIPLINES, generate_colossus2_assembly  # noqa: E402


@pytest.mark.integration
def test_colossus2_industrial_full_pipeline_and_deliverables():
  """Positive gate: >10,000 components, 0 clashes, 9/9 multi-physics pass, valid USD/IFC/DXF and 7 design books."""
  run = subprocess.run([sys.executable, "-B", str(TOOLS_DIR / "build_colossus2_industrial.py")],
                       check=True, capture_output=True, text=True, timeout=480)
  result = json.loads(run.stdout)
  assert result["status"] == "pass"
  assert result["total_components"] >= 10_000
  assert result["hard_clash_count"] == 0
  assert all(result["domain_statuses"].values()), f"Failed domains: {result['domain_statuses']}"

  artifacts = result["artifacts"]

  # 1. Verify OpenUSD stage integrity
  stage = Usd.Stage.Open(artifacts["openusd"])
  assert stage is not None
  root = stage.GetDefaultPrim()
  assert root.IsValid()
  assert root.GetCustomDataByKey("total_components") == result["total_components"]

  # 2. Verify IFC4X3 coordination model integrity
  ifc_model = ifcopenshell.open(artifacts["ifc4x3"])
  assert ifc_model.schema == "IFC4X3"
  assert len(ifc_model.by_type("IfcBuildingStorey")) == len(DISCIPLINES)
  assert len(ifc_model.by_type("IfcProduct")) >= 1_500

  # 3. Verify 2D CAD DXF integrity
  dxf_doc = ezdxf.readfile(artifacts["dxf"])
  assert len(list(dxf_doc.modelspace())) >= 1_500

  # 4. Verify all 7 design book volumes exist and contain zero N/A placeholders
  for key in (
    "vol00_overview",
    "vol01_architecture",
    "vol02_structure",
    "vol03_plumbing_fire",
    "vol04_hvac_liquid",
    "vol05_electrical_power",
    "vol06_elv_fabric",
  ):
    text = Path(artifacts[key]).read_text(encoding="utf-8")
    assert len(text) > 1_500
    assert "N/A" not in text, f"Found unresolved N/A in {key}"
    assert "OSINT CONCEPT TWIN" in text

  # 5. Verify immutable SHA-256 signoff bundle
  signoff = json.loads(Path(artifacts["signoff_bundle"]).read_text(encoding="utf-8"))
  assert signoff["overall_status"] == "pass"
  assert len(signoff["input_hashes"]) >= 8
  assert len(signoff["artifact_hashes"]) >= 12


@pytest.mark.unit
def test_colossus2_counterexample_memphis_pg25_freeze_rejected(tmp_path: Path):
  """Negative gate: downgrading FWS glycol from PG35 to PG25 at Memphis -9.4 C must trigger THM-FREEZE-001."""
  study = json.loads((PROJECT_ROOT / "src" / "thermal.study.json").read_text(encoding="utf-8"))
  study["coolant_loops"]["fws_fluid"] = "PG25"
  study["coolant_loops"]["fws_glycol_mass_frac"] = 0.25
  tmp_study = PROJECT_ROOT / "build" / "_tmp_pg25_counterexample.json"
  tmp_study.write_text(json.dumps(study), encoding="utf-8")
  try:
    report = evaluate_thermal_project(
      PROJECT_ROOT,
      study_file="build/_tmp_pg25_counterexample.json",
      run_l3_fem=False,
      run_l3_cfd=False,
    )
    assert report["engineering_gate_status"] == "fail"
    rules = {v.get("rule") for v in report.get("violations", [])}
    assert "THM-FREEZE-001" in rules
  finally:
    tmp_study.unlink(missing_ok=True)


@pytest.mark.unit
def test_colossus2_counterexample_undersized_relief_vent_rejected():
  """Negative gate: undersized FK-5-1-12 pressure-relief vent must fail NFPA 2001 overpressure check."""
  fire = json.loads((PROJECT_ROOT / "src" / "fire_lightning.json").read_text(encoding="utf-8"))
  bad_gas = copy.deepcopy(fire["gas_suppression"])
  bad_gas["provided_vent_area_m2"] = 0.25
  res = evaluate_gas_suppression(bad_gas)
  assert res["status"] == "fail"


@pytest.mark.unit
def test_colossus2_assembly_capacity_margins():
  """Verify N+1 capacity margins across liquid cooling, air cooling, and transformers."""
  manifest = json.loads((PROJECT_ROOT / "src" / "colossus2_manifest.json").read_text(encoding="utf-8"))
  asm = generate_colossus2_assembly(manifest)
  caps = asm["summary_capacities"]
  assert asm["total_components"] >= 10_000
  assert caps["installed_cdu_capacity_mw"] > caps["liquid_cooling_load_mw"] * 1.25
  assert caps["installed_crah_capacity_mw"] > caps["air_cooling_load_mw"] * 1.20
  assert caps["installed_transformer_mva"] >= 300.0
  assert asm["spatial_audit"]["top_clearance_above_gb300_m"] >= 0.50
