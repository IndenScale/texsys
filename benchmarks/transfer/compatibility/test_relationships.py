"""Small witnesses of unsupported and unambiguous type selections."""

import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import relationships as r  # noqa:E402


def select(names, types, maker="M"):
  return r.resolve({r.TYPE: names}, maker, r.catalogue(types))


def test_local_scope_and_retraction():
  docs = {
    "a": dict(manufacturer="M", name="Type 1", slug="one"),
    "b": dict(manufacturer="N", name="Type 1", slug="one"),
  }
  assert select(["Type 1"], docs) == {"a"}
  assert select(["Type 1"], docs, "N") == {"b"}
  assert select(["one"], docs) is None
  assert select(["Type 1"], docs, "P") is None
  assert select(["Type 1", "Type 1"], docs) is None
  docs["generic"] = dict(name="Type 1", slug="one")
  assert select(["Type 1"], docs) is None
  assert select(["Type 1"], docs, "P") == {"generic"}
  assert select([], docs) == set()
  docs.pop("a")
  assert select(["Type 1"], docs) == {"generic"}


def test_empty_ambiguity_and_intersection():
  a = frozenset({"a", "b"})
  b = frozenset({"b"})
  c = frozenset({"c"})
  options = {"u": b, "v": c, "x": frozenset(), "y": None}
  edges, d = r.compare({"h": [a, None, set()], "u": [a]}, options, {"h": "outer", "u": "nested"})
  assert edges == [dict(parent="h", position=0, child="u", witnesses=["b"])]
  assert d["outer"]["pairs"] == 12 and d["outer"]["unspecified_pairs"] == 4
  assert d["outer"]["disjoint_pairs"] == 1 and d["outer"]["unknown_pairs"] == 6
  assert d["nested"]["pairs"] == 3 and not d["nested"]["explicit_pairs"]
  assert d["nested"]["unknown_pairs"] == 1


def test_yaml_rejects_indirection():
  with pytest.raises(ValueError):
    r.project(b"manufacturer: M\nmanufacturer: N\n")
  with pytest.raises(ValueError):
    r.project(b"module_bay_types: &x [x]\nmodules: *x\n")
  raw = b"manufacturer: M\nmodule-bays:\n  - name: Bay\n    position: '1'\n    module_bay_types: [T]\n"
  assert r.independent([raw.decode()]) == [r.project(raw)[0]]
