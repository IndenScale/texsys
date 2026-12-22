"""Check the reaction and load-intensity audits at the reported precision and before rounding."""

from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from texsys.locked_assets import locked_package_roots
from texsys_datacenter.synthesis import evaluate_floor_patch, row_floor_trial
from texsys_structure.steel_hall_simready import evaluate_steel_hall, verify_portal_equilibrium

ROOT = Path(__file__).resolve().parents[1] / "examples"


def test_hall_gravity_takeoff_and_reaction_loss():
  base = ROOT / "steel-hall-simready-shell"
  source = json.loads((base / "src/steel-hall.spec.json").read_text())
  result = evaluate_steel_hall(base)["structural_verification"]
  basis = result["equilibrium_input"]
  solved = verify_portal_equilibrium(basis)
  assert result["equilibrium"] == solved
  assert solved["status"] == "pass"
  load = source["loads_and_fire"]
  geo = source["geometry"]
  area = geo["span_m"] * geo["bay_spacing_m"]
  assert basis["gravity_kn"]["roof_dead"] == pytest.approx(area * load["dead_load_kpa"])
  assert basis["gravity_kn"]["roof_live_or_snow"] == pytest.approx(area * max(load["snow_load_kpa"], load["live_load_kpa"]))
  assert solved["reaction_kn"] == pytest.approx(solved["applied_kn"], abs=1e-5)
  for support in ("N_LB", "N_RB"):
    test = deepcopy(basis)
    test["reactions_kn"][support] = 0
    assert verify_portal_equilibrium(test)["error_pct"] == pytest.approx(50, abs=1e-4)
    assert verify_portal_equilibrium(test)["violations"][0]["rule"] == "HALL-STEEL-003"
    del test["reactions_kn"][support]
    assert verify_portal_equilibrium(test)["status"] == "indeterminate"
  test = deepcopy(basis)
  test["combination"] = "ULS_GRAV"
  assert verify_portal_equilibrium(test)["status"] == "indeterminate"
  test = deepcopy(basis)
  test["gravity_kn"]["columns"] = math.nan
  assert verify_portal_equilibrium(test)["status"] == "indeterminate"


def test_load_gate_uses_unrounded_force_and_remains_separate_from_slab_design():
  project = ROOT / "aidc-row-study"
  data, assembly = [json.loads((project / "src" / path).read_text()) for path in ("derived-design.json", "assembly.json")]
  roots = locked_package_roots(project)
  trial = row_floor_trial(data, assembly, roots)
  assert trial["status"] == "indeterminate" and trial["missing_evidence"]
  patches = trial["patches"]
  for rack in ("NVL-ROW1-01", "NVL-ROW1-02"):
    check = patches[rack]["result"]
    assert check["pressure_kpa"] == pytest.approx(1497 * 9.80665 / 1000 / (0.6 * 1.068))
    assert check["violations"][0]["rule"] == "DRC-FLOOR-LOAD"
    assert check["required_area_m2"] == pytest.approx(1497 * 9.80665 / 13500)
  xdu = patches["XDU-01"]
  assert xdu["input"]["mass_kg"] == 780
  assert xdu["result"]["pressure_kpa"] == pytest.approx(780 * 9.80665 / (900 * 1.243))
  assert xdu["result"]["status"] == "pass"
  for field in ("limit_kpa", "area_m2", "mass_kg", "background_kpa"):
    row = deepcopy(xdu["input"])
    del row[field]
    assert evaluate_floor_patch(row)["status"] == "indeterminate"
  row = deepcopy(xdu["input"])
  row["limit_kpa"] = xdu["result"]["pressure_kpa"] - 1e-8
  assert evaluate_floor_patch(row)["status"] == "fail"
  data["racks"][0]["placement_id"] = "ABSENT"
  assert not row_floor_trial(data, assembly, roots)["patches"]
