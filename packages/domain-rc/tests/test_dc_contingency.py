"""Independent source-line-load solution and contingency regression tests."""

import math

import pytest

from texsys_domain_rc.dc_contingency import dc_contingency_study


def grid():
  return {
    "volts": 800,
    "min_volts": 776,
    "sources_ohm": {"A": 0.002, "B": 0.002},
    "loads_kw": {"C": 240.0},
    "branches": [{"id": key, "from_bus": key, "to_bus": "C", "r_ohm": 0.01, "ampacity_a": 330} for key in "AB"],
  }


def test_parallel_and_surviving_feeder():
  network = grid()
  result = dc_contingency_study(network)
  assert result["status"] == "pass"
  assert len(result["cases"]) == 5
  for i, case in enumerate(result["cases"]):
    r = 0.012 if i else 0.006
    v = (800 + math.sqrt(800**2 - 4 * r * 240000)) / 2
    assert case["voltage_v"]["C"] == pytest.approx(v, abs=1e-6)
    assert sum(case["current_a"].values()) == pytest.approx(240000 / v, abs=1e-5)
    assert case["max_kcl_residual_a"] < 1e-5
  network["branches"][0]["ampacity_a"] = 250
  report = dc_contingency_study(network)
  assert report["cases"][0]["status"] == "pass"
  assert report["failed_cases"] == 2
  assert report["cases"][2]["overload"] == ["A"]
  network["min_volts"] = 797
  assert dc_contingency_study(network)["cases"][1]["undervoltage"] == ["C"]


def test_island_and_nonconvergence_are_not_success():
  network = grid()
  network["branches"].pop()
  assert dc_contingency_study(network)["cases"][1]["unserved"] == ["C"]
  network = grid()
  network["loads_kw"]["C"] = 14000
  assert dc_contingency_study(network)["unresolved"]


@pytest.mark.parametrize(
  "field,value", [("r_ohm", 0), ("ampacity_a", None), ("r_ohm", math.nan), ("to_bus", "D"), ("id", "B")]
)
def test_bad_branch(field, value):
  network = grid()
  network["branches"][0][field] = value
  with pytest.raises(ValueError):
    dc_contingency_study(network)


def test_missing_or_unexpected_evidence():
  network = grid()
  del network["volts"]
  with pytest.raises(ValueError):
    dc_contingency_study(network)
  network = grid()
  network["branches"][0]["waive"] = True
  with pytest.raises(ValueError):
    dc_contingency_study(network)


def test_passive_tees_open_tie_and_isolated_stub():
  net = grid()
  net["junctions"] = ["J", "stub"]
  a, b = net["branches"]
  net["branches"] = [
    dict(a, to_bus="J", r_ohm=0.005),
    dict(a, id="JC", from_bus="J", r_ohm=0.005),
    b,
    dict(b, id="tail", to_bus="stub"),
    dict(b, id="reserve", open=True),
  ]
  cases = dc_contingency_study(net)["cases"]
  assert len(cases) == 7
  assert cases[0]["voltage_v"]["C"] == pytest.approx(dc_contingency_study(grid())["cases"][0]["voltage_v"]["C"])
  assert cases[0]["current_a"]["A"] == pytest.approx(cases[0]["current_a"]["JC"])
  assert "reserve" not in cases[0]["current_a"]
  assert next(c for c in cases if c["removed"] == "tail")["deenergized_junctions"] == ["stub"]
  assert all(c["status"] == "pass" for c in cases)


@pytest.mark.parametrize("junctions", [["C"], ["A"], ["J", "J"], [""], "J"])
def test_invalid_passive_inventory(junctions):
  with pytest.raises(ValueError):
    dc_contingency_study(dict(grid(), junctions=junctions))


def test_weak_network_finds_positive_high_voltage_solution():
  net = grid()
  net["loads_kw"]["C"] = 13000
  case = dc_contingency_study(net)["cases"][1]
  expected = (800 + math.sqrt(800**2 - 4 * 0.012 * 13e6)) / 2
  assert case["voltage_v"]["C"] == pytest.approx(expected, abs=1e-5)
  assert case["status"] == "fail"
  assert case["max_kcl_residual_a"] < 1e-4
