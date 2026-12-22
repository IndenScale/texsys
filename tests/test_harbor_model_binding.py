"""Regression coverage for verifier-controlled equipment selection in Harbor T09–T11."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys

import pytest

from texsys.dependencies import lock_project
from texsys.evidence import canonical_digest, file_digest
from texsys.harbor_grader import _evaluate_slow_loop_gate, _load_datacenter_cosim
from texsys.harbor_model_binding import ModelBindingError, bind_cooling_models
from texsys.project import ProjectError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from benchmarks.harbor.validate_tasks import TASKS_DIR, stage_local_workspace  # noqa: E402

pytestmark = pytest.mark.harbor
CARRIER = "@aidc-vendor-pdk/carrier-30xv-500t-air-chiller"


def _stage(tmp_path, prefix="t11"):
  task = next(TASKS_DIR.glob(f"{prefix}-*"))
  ws = stage_local_workspace(task, tmp_path / prefix)
  spec = json.loads((task / "tests/grader_spec.json").read_text())
  req = json.loads((ws / "specs/prd.json").read_text())["requirements"]
  doc = {
    "pdk_refs": {role: req["vendor_pdk_modules"][role] for role in ("chiller", "cdu")},
    "racks": [{"power_kw": 120.0, "liquid_cooling_fraction": 0.9}] * 24,
    "thermal_plant": {"cdu_count": 4, "cdu_rated_kw": 1350, "chiller_unit_kw": 1800, "buffer_tank_volume_m3": 55},
    "site_conditions": {"wet_bulb_c": req["wet_bulb_c"], "fws_supply_c": 22.0},
  }
  return ws, spec, doc


@pytest.mark.parametrize("prefix", ["t09", "t10", "t11"])
def test_verified_assets_supply_the_actual_slow_loop_evaluations(tmp_path, prefix):
  ws, spec, doc = _stage(tmp_path, prefix)
  report = _evaluate_slow_loop_gate(ws, doc, None, spec)
  assert report["status"] == "pass", report["failures"]
  assert report["passed_count"] == 3
  binding = report["model_bindings"]
  assert binding["package"]["digest"] == spec["expected_manifest"]["locked_packages"]["aidc-vendor-pdk"]
  assert binding["cdu"]["model_number"] == "Liebert-XDU-1350"
  assert binding["chiller"]["model_number"] == "YORK-YZ-600RT"
  assert binding["conditions"]["chw_supply_c"]["source"].startswith("grader_spec.")
  for role in ("cdu", "chiller"):
    asset = ROOT / "packages/aidc-vendor-pdk" / binding[role]["asset"]
    assert binding[role]["asset_digest"] == file_digest(asset)
    assert binding[role]["table_digest"] == canonical_digest(json.loads(asset.read_text()))
    for scenario in report["scenarios"]:
      point = scenario["curve_evidence"][role]
      assert point["table_digest"] == binding[role]["table_digest"]
      assert point["source"] == binding[role]["source"]
      assert point["clamped_axes"] == [] and not point["extrapolated"]
      assert scenario["energy_conservation"]["relative_error_pct"] < 0.05
  first = report["scenarios"][0]["curve_evidence"]
  assert first["cdu"]["inputs"]["fws_supply_c"] == 22.0
  assert first["chiller"]["inputs"]["chw_supply_c"] == 18.0
  if prefix == "t11":
    # Full load and 18 °C CHW. Interpolate the actual YORK knots at 12/20 °C wet bulb.
    factor = 1.16 + (1.11 - 1.16) * (18.5 - 12) / 8
    assert first["available_chiller_unit_kw"] == pytest.approx(1800 * factor)
    assert first["chiller"]["outputs"]["cop"]["value"] == pytest.approx(11.5 + (9 - 11.5) * 6.5 / 8)


def test_swap_requires_a_new_trusted_prd_and_the_correct_physical_axes(tmp_path):
  ws, spec, doc = _stage(tmp_path)
  original = _evaluate_slow_loop_gate(ws, doc, None, spec)
  doc["pdk_refs"]["chiller"] = CARRIER
  assert _evaluate_slow_loop_gate(ws, doc, None, spec)["status"] == "fail"
  prd = ws / "specs/prd.json"
  data = json.loads(prd.read_text())
  data["requirements"]["vendor_pdk_modules"]["chiller"] = CARRIER
  prd.write_text(json.dumps(data))
  with pytest.raises(ModelBindingError, match="PRD-DIGEST-MISMATCH"):
    bind_cooling_models(ws, doc, spec)
  # Simulate a new verifier-owned task, independent of the original task authority.
  spec["immutable_files"]["specs/prd.json"] = hashlib.sha256(prd.read_bytes()).hexdigest()
  with pytest.raises(ModelBindingError, match="ambient_dry_bulb_c"):
    bind_cooling_models(ws, doc, spec)
  doc["site_conditions"].update(ambient_dry_bulb_c=35.0, chw_supply_c=12.0)
  doc["thermal_plant"]["chiller_unit_kw"] = 1760.0
  changed = _evaluate_slow_loop_gate(ws, doc, None, spec)
  assert changed["status"] == "pass", changed["failures"]
  assert changed["digest"] != original["digest"]
  assert changed["model_bindings"]["digest"] != original["model_bindings"]["digest"]
  point = changed["scenarios"][0]["curve_evidence"]
  assert point["chiller"]["model"] == CARRIER.split("/")[1]
  assert point["chiller"]["inputs"] == {"load_fraction": 1.0, "ambient_dry_bulb_c": 35.0}
  assert point["chiller"]["outputs"]["cop"]["value"] == pytest.approx(2.613)
  assert point["available_chiller_unit_kw"] == 1760.0


@pytest.mark.parametrize(("axis", "value"), [("fws_supply_c", 34.1), ("wet_bulb_c", 28.1), ("chw_supply_c", 18.1)])
def test_explicit_out_of_bounds_temperatures_are_never_clamped(tmp_path, axis, value):
  ws, spec, doc = _stage(tmp_path)
  doc["site_conditions"][axis] = value
  result = _evaluate_slow_loop_gate(ws, doc, None, spec)
  assert result["status"] == "indeterminate"
  assert result["passed_count"] == 0
  key = "rejected_cdu" if axis == "fws_supply_c" else "chiller"
  point = result["scenarios"][0]["curve_evidence"][key]
  assert point["out_of_range_axes"][axis]["value"] == value
  assert point["clamped_axes"] == [] and not point["outputs"]


def test_missing_ref_condition_or_verified_package_has_no_fallback(tmp_path):
  ws, spec, doc = _stage(tmp_path)
  ref = doc["pdk_refs"].pop("cdu")
  with pytest.raises(ModelBindingError, match="MISSING-COOLING-REF"):
    bind_cooling_models(ws, doc, spec)
  doc["pdk_refs"]["cdu"] = ref
  del spec["slow_loop"]["assumptions"]
  with pytest.raises(ModelBindingError, match="chw_supply_c"):
    bind_cooling_models(ws, doc, spec)
  doc["site_conditions"]["chw_supply_c"] = 18
  spec["expected_manifest"]["locked_packages"]["aidc-vendor-pdk"] = "*"
  with pytest.raises(ModelBindingError, match="LOCK-MISMATCH"):
    bind_cooling_models(ws, doc, spec)
  (ws / "texsys.lock").unlink()
  with pytest.raises(ProjectError):
    _load_datacenter_cosim(ws)


@pytest.mark.parametrize("mutation", ["remove", "wrong-model", "wrong-unit"])
def test_missing_or_incompatible_table_in_an_independently_locked_package(tmp_path, mutation):
  ws, spec, doc = _stage(tmp_path)
  original = ROOT / "packages/aidc-vendor-pdk"
  vendor = tmp_path / "external" / "aidc-vendor-pdk"
  shutil.copytree(original, vendor, ignore=shutil.ignore_patterns("build", "__pycache__", ".venv"))
  # Keep the exact same transitive ocp-pdk path as the datacenter dependency.
  manifest = vendor / "texsys.toml"
  manifest.write_text(manifest.read_text().replace("../ocp-pdk", str(ROOT / "packages/ocp-pdk")))
  manifest = ws / "texsys.toml"
  manifest.write_text(manifest.read_text().replace(str(original), str(vendor)))
  asset = vendor / "src/library/modules/york-yz-600rt-chiller/assets/liberty.json"
  table = json.loads(asset.read_text())
  if mutation == "remove":
    asset.unlink()
    expected = "COOLING-MODULE-UNAVAILABLE"
  elif mutation == "wrong-model":
    table["model"] = "different-chiller"
    asset.write_text(json.dumps(table))
    expected = "COOLING-MODEL-MISMATCH"
  else:
    table["axes"][1]["unit"] = "K"
    asset.write_text(json.dumps(table))
    expected = "COOLING-LIBERTY-INCOMPATIBLE"
  packages = lock_project(ws).packages
  with pytest.raises(ModelBindingError, match="LOCK-MISMATCH"):
    bind_cooling_models(ws, doc, spec)
  spec["expected_manifest"]["locked_packages"] = {p.name: p.digest for p in packages}
  with pytest.raises(ModelBindingError, match=expected):
    bind_cooling_models(ws, doc, spec)
