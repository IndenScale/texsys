"""The room, the solver benchmark, and the project-only comparison have different scopes."""

import json
from pathlib import Path

import pytest

from texsys_hvac import airflow_cfd_openfoam as air


@pytest.fixture
def study():
  return json.loads(
    (Path(__file__).resolve().parents[1] / "examples/aidc-thermal-cooling/src/thermal.study.json").read_text()
  )


@pytest.mark.parametrize(
  ("project", "index", "expected"),
  [
    (0.25, 0.11, "fail"),
    (0.25, 0.10, "indeterminate"),
    (0.25, 0.08, "pass"),
    (0.075, 0.08, "fail"),
  ],
)
def test_engineering_profile_keeps_the_stricter_limit(monkeypatch, study, project, index, expected):
  cfg = study["l3_airflow_cfd"]
  cfg.update(max_shi=project, duct=True)
  calls = []

  def controlled(current, state, *, refinement, duct, bind_samples, **kw):
    calls.append((refinement, duct, bind_samples))
    assert current["l3_airflow_cfd"]["max_shi"] == min(project, 0.10)
    hits = [{"rule": "THM-L3-CFD-HOTSPOT-001"}] if index > min(project, 0.10) else []
    return {
      "rack_inlet_probes_c": [21.0, 21.0, 21.0],
      "max_rack_inlet_c": 21.0,
      "rack_exhaust_c": 32.0,
      "crah_return_c": 36.0,
      "converged": True,
      "boundary_flux": {"unbound_backflow": False},
      "shi": index,
      "observed_exceedances": hits,
      "status": "fail" if hits else "pass",
      "violations": hits,
    }

  monkeypatch.setattr(air, "_run_grid", controlled)
  result = air.run_qualified_airflow_cfd(study, {"bay_air_heat_w": 40000})
  assert result["status"] == expected and result["engineering_release"] is False
  assert cfg["max_shi"] == project
  assert calls == [(i, False, True) for i in (1, 2, 3)]


@pytest.mark.parametrize("bad", [None, False, -0.5, float("nan"), 2.0, "0.15"])
def test_no_invalid_or_absent_limit_may_be_healed(study, bad, monkeypatch):
  monkeypatch.setattr(air, "_run_grid", lambda *a, **kw: pytest.fail("unexpected solve"))
  study["l3_airflow_cfd"]["max_shi"] = bad
  for solve in (air.run_hotspot_verification, air.run_qualified_airflow_cfd):
    result = solve(study, {"bay_air_heat_w": 40000})
    assert result["status"] == "indeterminate" and result["index_limits"]["effective_max_shi"] is None
    json.dumps(result, allow_nan=False)


def test_duct_cannot_override_failed_room_or_missing_supply(study, monkeypatch):
  cfg = study["l3_airflow_cfd"]
  cfg.pop("supply_temp_c")
  r = air.run_hotspot_verification(study, {"bay_air_heat_w": 40000})
  assert r["status"] == "indeterminate" and r["scope"] == "synthetic-vertical-duct"
  assert r["unresolved"] == [{"target": "verification_duct", "reason": "unbound-or-invalid-cfd-boundary"}]
  cfg["supply_temp_c"] = 20.0
  monkeypatch.setattr(air, "_run_grid", lambda *a, **kw: {"status": "error", "reason": "solver-crash"})
  for solve in (air.run_hotspot_verification, air.run_qualified_airflow_cfd):
    assert solve(study, {"bay_air_heat_w": 40000})["status"] == "error"


def test_thermal_probes_are_bound_to_containing_cells():
  field = [300.0] * (22 * 4 * 18)
  field[0] = 301.0
  # Point on a face. Both possible adjacent cells are admissible, an arbitrary remote cell is not.
  xyz = [(0.2, 0.1, 0.1)]
  assert air._sample_cells(1, xyz, [27.85], field, duct=False) == [[0]]
  assert air._sample_cells(1, xyz, [26.85], field, duct=False) == [[1]]
  field[0], field[-1] = field[-1], field[0]
  with pytest.raises(ValueError, match="does-not-match-cell"):
    air._sample_cells(1, xyz, [27.85], field, duct=False)
  # Cell zero in block 3 follows all 7+6 columns of the preceding blocks.
  assert air._sample_cells(1, [(2.7, 0.1, 0.1)], [26.85], field, duct=False) == [[(7 + 6) * 4 * 18]]
