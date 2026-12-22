"""Non-converged field data, shifted probes and missing inputs are never acceptance evidence."""

import json
from pathlib import Path

import pytest

from texsys_hvac import airflow_cfd_openfoam as solver


@pytest.fixture
def boundary():
  project = Path(__file__).resolve().parents[1] / "examples/aidc-thermal-cooling"
  study = json.loads((project / "src/thermal.study.json").read_text())
  return study, {"bay_air_heat_w": 40000.0}


@pytest.mark.parametrize("key", ["supply_temp_c", "supply_velocity_m_s", "iterations", "max_rack_inlet_c",
                                  "max_shi", "image_digest", "bay_air_heat_w", "rack_count", "liquid_cooling_fraction"])
def test_required_boundary_must_be_present(boundary, key, monkeypatch):
  study, air = boundary
  monkeypatch.setattr(solver, "_run_grid", lambda *a, **kw: pytest.fail("Must not start an unbound case"))
  for obj in (study["l3_airflow_cfd"], air, study["it_load"]):
    obj.pop(key, None)
  assert solver.run_l3_airflow_cfd(study, air)["status"] == "indeterminate"


def test_reject_foreign_heat_even_with_same_mesh(boundary, monkeypatch):
  study, air = boundary
  monkeypatch.setattr(solver, "_run_grid", lambda *a, **kw: pytest.fail("Unrelated thermal result"))
  air["bay_air_heat_w"] = 36000
  assert solver.run_l3_airflow_cfd(study, air)["reason"] == "unbound-or-invalid-cfd-boundary"


def test_observation_positions_cannot_shift(tmp_path):
  channel = tmp_path / "readings"
  channel.write_text("# headers\n24 290 291 292 293 294\n")
  assert solver._observations(channel, 5, 24) == [290, 291, 292, 293, 294]
  for data in ("23 290 291 292 293 294", "24 290 nan 292 293 294", "24 290 291 292 293", "24 290 x 292 293 294"):
    channel.write_text(data)
    with pytest.raises(ValueError):
      solver._observations(channel, 5, 24)


def test_mesh_band_distinguishes_inconclusive_hotspot_from_boundary_failure(boundary, monkeypatch):
  study, air = boundary
  cfg = study["l3_airflow_cfd"]
  cfg.update(iterations=150)
  current = {"converged": True, "offset": 0., "inlet": 25., "index": 0.1}

  def controlled_grid(*args, refinement, **kw):
    temp = current["inlet"] + (current["offset"] if refinement == 2 else 0)
    hits = [{"rule": "THM-L3-CFD-HOTSPOT-001"}] if temp > cfg["max_rack_inlet_c"] else []
    return {"status": "fail" if hits else "pass", "max_rack_inlet_c": temp, "crah_return_c": 30.,
            "rack_inlet_probes_c": [temp, temp - .2, temp - .4], "boundary_flux": {"unbound_backflow": False},
            "rack_exhaust_c": 32., "shi": current["index"], "converged": current["converged"],
            "observed_exceedances": hits, "violations": hits}

  monkeypatch.setattr(solver, "_run_grid", controlled_grid)
  assert solver.run_l3_airflow_cfd(study, air)["status"] == "pass"
  current.update(inlet=26.9, offset=0.2)
  assert solver.run_l3_airflow_cfd(study, air)["status"] == "indeterminate"
  current.update(inlet=27.00001, offset=0.)
  assert solver.run_l3_airflow_cfd(study, air)["status"] == "fail"
  current["converged"] = False
  unreliable = solver.run_l3_airflow_cfd(study, air)
  assert unreliable["status"] == "indeterminate" and not unreliable["violations"]
  cfg["supply_temp_c"] = 29.5
  boundary_failure = solver.run_l3_airflow_cfd(study, air)
  assert boundary_failure["status"] == "fail"
  assert boundary_failure["violations"][0]["basis"] == "inlet-boundary-lower-bound"
