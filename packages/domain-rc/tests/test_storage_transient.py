"""Hand calculations for two stores feeding two loads with fixed allocation."""

import pytest

from texsys_domain_rc.storage_transient import storage_transient


def inputs():
  header = {"schema_version": 1, "scope": "room", "frame": "plant", "baseline": "as-designed"}
  pairs = [(tank, load) for tank in ("A", "B") for load in ("X", "Y")]
  network = {**header, "kind": "domain-netlist", "domain": "thermal", "origin": "physical", "complete": True,
             "unresolved": [], "scene_digest": "scene", "source_digest": "water", "junctions": [],
             "terminals": {"X": {}, "Y": {}},
             "connections": {a+b: {"ports": [a, b]} for a, b in pairs},
             "stores": {a: {"prim": "/"+a, "bounds_m": [[0, 0, 0], [1, 1, 1]]} for a in ("A", "B")},
             "hydraulic_topology": {"supply": {a+b: [a, b] for a, b in pairs}, "return": {b+a: [b, a] for a, b in pairs}}}
  inventory = {**header, "kind": "storage-inventory", "complete": True, "tanks": {
    k: {"minimum_level_m": 0, "initial_level_m": 1, "usable_fraction": 1, "heat_capacity_kwh_m3_k": 1,
        "usable_delta_k": capacity, "max_discharge_kw": 10, "source": "inventory"} for k, capacity in (("A", 5), ("B", 10))}}
  interval = {"start_min": 0, "end_min": 60, "unavailable_segments": [], "source": "sequence",
              "available_discharge_kw": {"A": 10, "B": 10},
              "terminals": {k: {"load_kw": 5, "other_delivered_kw": 0, "dispatch_fraction": {"A": .5, "B": .5}} for k in ("X", "Y")}}
  schedule = {**header, "kind": "cooling-sequences", "cases": {
    "outage": {"source": "loss of cooling", "intervals": [interval, {**interval, "start_min": 60, "end_min": 90}]}}}
  return network, inventory, schedule


def test_depletion_shared_between_terminals():
  network, inventory, schedule = inputs()
  result = storage_transient(network, inventory, schedule)["cases"]["outage"]["storage_only"]
  first, second = result["intervals"]
  assert first["final_kwh"] == {"A": 0, "B": 5}
  assert first["unserved_kwh"] == {"X": 0, "Y": 0}
  assert result["first_shortfall_min"] == 60
  assert second["unserved_kwh"] == {"X": 1.25, "Y": 1.25}
  assert result["remaining_kwh"] == {"A": 0, "B": 2.5}
  assert all(r["energy_balance_residual_kwh"] == pytest.approx(0) for r in result["intervals"])


def test_interrupted_record_and_missing_case_source():
  network, inventory, schedule = inputs()
  schedule["cases"]["outage"]["intervals"][1]["start_min"] = 65
  schedule["cases"]["unqualified"] = {}
  result = storage_transient(network, inventory, schedule)
  assert not result["complete"]
  first = result["cases"]["outage"]["service"]
  assert first["first_shortfall_min"] is None and first["confirmed_through_min"] == 60
  assert first["unresolved"]
  assert "unqualified" not in result["cases"]
