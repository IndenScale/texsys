"""Low-cost evidence for port roles, mixed evidence and shared outages. No hardware required."""

from pathlib import Path
from copy import deepcopy
import json
import os
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fiber_input as f  # noqa:E402
from fiber_input import sonic, Outside  # noqa:E402


def document():
  return {
    "manufacturer": "example",
    "model": "fixed",
    "interfaces": [
      {"name": "front1", "type": "100gbase-x-qsfp28"},
      {"name": "front2", "type": "100gbase-x-qsfp28", "enabled": False},
      {"name": "aux", "type": "100gbase-x-qsfp28", "mgmt_only": True},
      {"name": "lag1", "type": "lag"},
    ],
  }


def dynamic():
  block = dict(lanes="0,1", index="7,7", breakout_modes={"2x100G": ["one", "two"], "1x100G(1)": ["one"]})
  return dict(interfaces={"Ethernet0": block}), dict(interfaces={"Ethernet0": dict(default_brkout_mode="2x100G")})


def test_inactive_mode_does_not_change_default():
  # The old scanner required full use even for unused alternatives.
  with pytest.raises(Outside, match="partial_parent"):
    sonic.parts("1x100G(1)", 2)
  assert sonic.parts("1x100G(1)", 2, active=False) == ((1, 100000, (), 1),)
  assert sonic.parts("2x100G", 2) == ((2, 100000, (), 2),)
  with pytest.raises(Outside, match="partial_parent"):
    sonic.parts("1x100G(1)+2x100G(2)", 2, active=False)


@pytest.mark.parametrize(
  "mode", ["0x25G", "2x25G!", "2x25G(1)", "1x25G(0)", "1x25G(1)", "1x25G+1x25G", "9999999x25G", "2x25G[10G,10G]", None]
)
def test_bad_modes(mode):
  with pytest.raises(Outside):
    sonic.parts(mode, 2)


def test_shared_panel_is_a_single_outage():
  p = [
    sonic.row("Ethernet" + str(j), (j,), a, 100000, b)
    for j, (a, b) in enumerate([(7, "Ext"), (7, "Ext"), (8, "Ext"), (9, "Int")])
  ]
  ports = sonic.normalized(p)
  assert sorted(map(len, sonic.groups(ports, {})[0])) == [1, 2]
  bank = {"lower": ((0,), (), None), "upper": ((1, 2), (), None)}
  cells, proof = sonic.groups(ports, bank)
  assert len(cells) == 1 and proof["eligible"] == 3
  assert f.observe(cells, dict(proof, view="both"))["facts"]["classes"] == [[[100, 100, 100], 1]]
  with pytest.raises(Outside, match="duplicate_port"):
    sonic.normalized(p + p[:1])
  with pytest.raises(Outside, match="reused_lane"):
    sonic.normalized(p + [sonic.row("Ethernet4", (3,), 10, 10000, "Ext")])


def test_units_must_agree_across_readers():
  p = sonic.row("Ethernet0", (0, 1), 1, 100000, "Ext")
  table = {p.name: p}
  assert sonic.combine(table, table) == table
  with pytest.raises(Outside, match="static_dynamic_conflict"):
    sonic.combine(table, {p.name: sonic.row(p.name, p.lanes, p.index, 10000, p.role)})
  with pytest.raises(Outside):
    sonic.reconcile([p], {p.name: dict(alias="a", index=2, lanes="0,1", speed=100000)})
  with pytest.raises(ValueError):
    sonic.official(b"# not the pinned source")
  with pytest.raises(Outside):
    sonic.strict('{"interfaces":{},"interfaces":{}}')


def test_management_and_disabled_are_not_inventory():
  src = document()
  other = f.corroborate([json.dumps(src)])[0]
  result = f.netbox(src, other)
  assert result[0] == [[["front1", 100]]]
  edited = deepcopy(src)
  edited["interfaces"][0]["type"] = "100gbase-x-doesnotexist"
  with pytest.raises(Outside, match="yaml_disagreement"):
    f.netbox(edited, other)
  assert not f.netbox(edited, edited)[0]
  for k, v in [("mgmt_only", 0), ("speed", 1000), ("enabled", "false"), ("name", "front2"), ("name", "management0")]:
    changed = deepcopy(src)
    changed["interfaces"][0][k] = v
    with pytest.raises(Outside):
      f.netbox(changed, changed)
  with pytest.raises(Outside):
    f.named("manufacturer: a\nmodel: b\ninterfaces: [{name: x, name: y}]")
  with pytest.raises(Outside):
    f.named("manufacturer: a\nmodel: b\ninterfaces: [&a {name: x}, *a]")


def test_source_selection_never_uses_extension():
  a, b = dynamic()
  assert [f.route(json.dumps(v).encode())[0] for v in (a, b, document())] == ["platform", "defaults", "template"]
  for v in (
    b"{}",
    b"\x00",
    b'{"interfaces":[{}]}',
    b'{"interfaces":{"Ethernet0":{"default_brkout_mode":"2x100G","breakout_modes":{}}}}',
  ):
    with pytest.raises(Outside):
      f.route(v)


def test_native_readonly_agreement():
  name = os.environ.get("TEXSYS_SONIC_READER")
  if not name:
    pytest.skip("Use the pinned offline SONiC input to exercise native parsing")
  code = Path(name).read_bytes()
  a, b = dynamic()

  def make(doc):
    return json.dumps(doc).encode()

  fixed = b"# name lanes index speed\nEthernet0 0 7 100000\nEthernet1 1 7 100000\n"
  source = [fixed, make(a), make(b)]
  old = f.read_many(
    {
      "one": source,
      "two": source[::-1],
      "missing": [make(b)],
      "single": [fixed],
      "conflict": [fixed.replace(b"100000", b"25000"), *source[1:]],
    },
    code,
  )
  assert old["one"] == old["two"] and old["one"]["origin"]["view"] == "both"
  assert old["one"]["facts"] == old["single"]["facts"] == dict(kind="panel", classes=[[[100, 100], 1]])
  assert old["missing"]["reason"] == "missing_platform"
  assert old["conflict"]["reason"] == "static_dynamic_conflict"


def test_internal_index_cannot_split_an_outage():
  # A non-service port can connect the physical index of one group to the parent of another.
  ports = sonic.normalized(
    [
      sonic.row("Ethernet0", (0,), 0, 100000, "Ext"),
      sonic.row("Ethernet1", (1,), 1, 100000, "Ext"),
      sonic.row("Ethernet2", (2,), 0, 100000, "Int"),
    ]
  )
  cells, info = sonic.groups(ports, {"A": ((0,), (), None), "B": ((1, 2), (), None)})
  assert info["eligible"] == 2
  assert cells == [[["Ethernet0", 100], ["Ethernet1", 100]]]
