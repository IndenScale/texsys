"""False scope matches, stale rendered evidence, column alternatives and nonlocal collisions."""

from __future__ import annotations
from pathlib import Path
from dataclasses import replace
import re
import sys

from bs4 import BeautifulSoup
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reconcile_counts import arbitrate, bom, source, scenarios, Outside  # noqa:E402


def document():
  items = [
    "DGX Compute and Racks",
    (32, "DGX appliance", "M"),
    "Compute Fabric",
    (4, "Compute Leafs", "S1"),
    (2, "Compute Spines", "S2"),
    (123, "Transceivers on Leaf", "O"),
    (64, "Node-Leaf Cable", "A"),
    (96, "Leaf-Spine Cable", "Z"),
    "Storage Fabric",
    (306, "Leaf-Spine Cable", "B"),
  ]
  rows = "".join(
    ('<tr><td colspan="3">' + entry + "</td></tr>")
    if isinstance(entry, str)
    else "<tr><td>" + "</td><td>".join(map(str, entry)) + "</td></tr>"
    for entry in items
  )
  return (
    "<html><body><table><caption>Major components of the 2 SU, 32-node Example</caption><thead><tr><th>Count</th><th>Component</th><th>Recommended Model</th></tr></thead><tbody>"
    + rows
    + "</tbody></table></body></html>"
  )


def get(raw, original=None):
  tag = BeautifulSoup(original or raw, "lxml").find("table")
  grid = [
    [(c.get("rowspan", "1"), c.get("colspan", "1"), source.words(c)) for c in r.find_all(["td", "th"])]
    for r in tag.find_all("tr")
  ]
  shape = source.optical([[(int(x), int(y), s) for x, y, s in r] for r in grid])
  caption = dict(shown=True, caption=re.sub(r"\s+", "", source.words(tag.caption)), grid=shape)
  measurements = {"table/0": dict(match=True, shape=shape)}
  return bom.read_tables(raw.encode(), measurements, [caption])[0]


def chart():
  labels = (
    ("Node Count",),
    ("GPU Count",),
    ("SU Count",),
    ("Cable Count", "Spine"),
    ("Cable Count", "Leaf"),
    ("Cable Count", "Leaf-Spine"),
    ("Cable Count", "Node-Leaf"),
  )
  return source.Grid(
    "table/1", labels, (("32", "256", "2", "2", "4", "96", "64"), ("16", "128", "1", "1", "2", "48", "32")), (), "abc"
  )


def verify(grid=None, inventory=None):
  if inventory is None:
    inventory = {"bill": get(document())}
  audit = dict(blocked={}, claims={})
  return arbitrate(audit, {"grid": grid or chart()}, inventory)


def test_join_and_exclusions():
  sole = verify()
  assert len(sole["claims"]) == 1 and sole["blocked"] == {"missing_cross_reference": 1}
  facts = next(iter(sole["claims"].values()))["facts"]
  assert facts["scale"] == dict(nodes=32, units=2, gpus=256, leaves=4, spines=2)
  assert facts["populations"] == [["node_leaf", 64], ["leaf_spine", 96]]
  assert get(document())["other"][0][1] == "123"
  s = chart()
  t = replace(s, rows=s.rows[::-1], columns=tuple(reversed(s.columns)))
  t = replace(t, rows=tuple(tuple(reversed(row)) for row in t.rows))
  assert next(iter(verify(t)["claims"].values()))["facts"] == facts


@pytest.mark.parametrize(
  ("piece", "replacement"),
  [
    ("<body>", "<body hidden>"),
    ("32-node", "42-node"),
    ("32-node", "32+2-node"),
    ("Compute Leafs", "Spare Compute Leafs"),
    ("Compute Spines", "Compute Leafs"),
    ("Transceivers on Leaf", "Unassigned Cable"),
    ("Storage Fabric", "Compute Fabric"),
    ("Storage Fabric", "Compute fabric"),
    ("64</td>", "-64</td>"),
    ("64</td>", "64.0</td>"),
    ("Compute Fabric", "Management Fabric"),
    (">A<", "><"),
    ("DGX appliance", "DGX rack"),
    ("Leaf-Spine Cable", "Leaf-Spine Cable<sup>a</sup>"),
    ("Node-Leaf Cable", "Transceivers on Leaf"),
    ("2 SU", "2 or 8 SU"),
    ("Node-Leaf Cable", "Storage-Leaf Cable"),
  ],
)
def test_contrary_bill(piece, replacement):
  raw = document().replace(piece, replacement, 1)
  assert raw != document()
  if "Management Fabric" in raw:
    assert bom.read_tables(raw.encode(), {}, []) == []
    return
  assert "reason" in get(raw)


@pytest.mark.parametrize(
  "edit", [("2 SU", "4 SU"), (">32<", ">33<"), ("Storage Fabric", "Staging Fabric"), (">64<", ">65<"), (">A<", ">P<")]
)
def test_stale_grid_and_caption(edit):
  changed = document().replace(*edit)
  assert get(changed, document())["reason"] == "bill_view_disagrees"


@pytest.mark.parametrize(
  ("index", "new"),
  [(0, "16"), (1, "255"), (1, "288"), (2, "4"), (3, "4"), (4, "2"), (5, "97"), (6, "96"), (5, "96.0"), (2, "1")],
)
def test_wrong_dimensions_or_claim(index, new):
  g = chart()
  q = list(g.rows[0])
  q[index] = new
  result = verify(replace(g, rows=(tuple(q), g.rows[1])))
  assert not result["claims"]


def test_scope_boundary_and_competition():
  good = get(document())
  assert not verify(inventory={})["claims"]
  assert not verify(inventory={"a": good, "b": good})["claims"]
  assert not verify(inventory={"a": good, "b": dict(reason="hidden")})["claims"]
  stale = get(document().replace(">64<", ">65<"))
  conflict = verify(inventory={"b": stale})
  assert conflict["blocked"]["cable_count_disagreement"] == 1
  assert not conflict["claims"]
  previously_clear = verify()
  old = previously_clear["claims"].copy()
  result = arbitrate(previously_clear, {}, {"b": stale})
  assert not result["claims"] and result["reconciliation"]["suspended"] == old
  g = chart()
  assert not verify(replace(g, notes=("conditional",)))["claims"]
  with pytest.raises(Outside):
    scenarios(replace(g, columns=g.columns[:5] + (g.columns[5],) * 2))


def test_independent_integer_error_does_not_license_bad_row():
  grid = chart()
  ambiguous = replace(grid, rows=(grid.rows[0], ("16", "127", *grid.rows[1][2:])))
  result = verify(ambiguous)
  assert result["blocked"]["heterogeneous_population"] == 1 and len(result["claims"]) == 1
  assert not verify(
    ambiguous,
    {"different": get(document().replace("32-node", "16-node").replace(">32<", ">16<").replace("2 SU", "1 SU"))},
  )["claims"]
