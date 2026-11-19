import pytest

from texsys_domain_rc.assessment import assess
from texsys_domain_rc.netlist import compare_netlists, physical_netlist, schematic_netlist


def design(domain):
  header = {"schema_version": 1, "domain": domain, "scope": "test", "baseline": "A", "complete": True}
  devices = {"a.in": ("a", 0), "a.out": ("a", .1), "b.in": ("b", 2)}
  ports = {key: {"instance": item, "interface": "joint"} for key, (item, _) in devices.items()}
  intent = {**header, "kind": "domain-schematic", "ports": ports, "connections": {"line": ["a.out", "b.in"]}}
  placed = {key: {**port, "xyz_m": [devices[key][1], 0, 0]} for key, port in ports.items()}
  ends = [{"joint": "point-mate", "interface": "joint", "xyz_m": [.1, 0, 0], "tolerance_m": .001},
          {"port": "b.in"}]
  return intent, {**header, "kind": "port-layout", "frame": "equipment", "ports": placed,
                  "routes": {"route": {"ends": ends}}}


@pytest.mark.parametrize("domain", ["hydraulic", "electrical", "hvac", "thermal", "spatial"])
def test_lvs_on_discrete_interfaces(domain):
  intent, layout = design(domain)
  reference = schematic_netlist(intent)
  assert compare_netlists(reference, physical_netlist(layout))["status"] == "pass"
  layout["routes"]["route"]["ends"][0]["xyz_m"] = [0, 0, 0]
  mismatch = compare_netlists(reference, physical_netlist(layout))
  assert mismatch["status"] == "fail"
  assert mismatch["missing_connections"] == [("a.out", "b.in")]
  assert mismatch["extra_connections"] == [("a.in", "b.in")]


def test_unresolved_and_incomplete_evidence():
  intent, layout = design("electrical")
  reference = schematic_netlist(intent)
  layout["routes"]["route"]["ends"][0]["tolerance_m"] = .2
  result = compare_netlists(reference, physical_netlist(layout))
  assert result["status"] == "indeterminate"
  assert result["unresolved"][0]["candidates"] == ["a.in", "a.out"]
  layout["routes"]["extra"] = {"ends": [{"port": "a.in"}, {"port": "b.in"}]}
  assert compare_netlists(reference, physical_netlist(layout))["status"] == "fail"


def test_parallel_connections_and_revision():
  intent, layout = design("hydraulic")
  reference = schematic_netlist(intent)
  layout["routes"]["parallel"] = layout["routes"]["route"]
  assert compare_netlists(reference, physical_netlist(layout))["extra_connections"] == [("a.out", "b.in")]
  layout["baseline"] = "B"
  with pytest.raises(ValueError, match="baseline"):
    compare_netlists(reference, physical_netlist(layout))


def test_configured_predicate_and_missing_evidence():
  rule = {"allowed": 10, "rc": {"conditions": [{"left": "fact.gap", "relation": "minimum",
                                                "right": "parameter.allowed"}]}}
  assert assess(rule, {}) == "indeterminate"
  assert assess(rule, {"gap": 10}) == "pass"
  rule["allowed"] = 11
  assert assess(rule, {"gap": 10}) == "fail"
  del rule["allowed"]
  with pytest.raises(KeyError):
    assess(rule, {"gap": 10})
