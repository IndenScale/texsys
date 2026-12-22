"""Single-assertion controls including role, sign, case, proximity and service rounding."""

from pathlib import Path
import sys
from copy import deepcopy
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capacity_links as link  # noqa:E402
from scope_power import parse, context, combine, Incomplete  # noqa:E402
from scope_scan import confirm  # noqa:E402
from pdf_geometry import Mark, rows  # noqa:E402
from cells import Cell  # noqa:E402


def test_bounds_have_opposite_rounding():
  p = parse("currentitload:8.6mw")
  q = parse("plannedrackdensityupto8.6kw")
  assert [p["phase"], q["phase"]] == ["current", "planned"]
  c = link.fixtures()
  assert c["n"] == 92 and [v["fact"]["stress_w"] for v in c["anchors"]] == [1804, 852]
  z = link.service(p, c)
  assert set(z) == {"dualfeed", "central"} and z["dualfeed"]["stress_w"] == 8650000
  assert link.service(q, c) == {"cabinet": dict(ceiling_w=8600, half_step_w=[50, 1], budget_w=8550, draw_w=[1804, 852])}
  bad = dict(q, relation="mean")
  with pytest.raises(ValueError):
    link.service(bad, c)


@pytest.mark.parametrize(
  "line",
  [
    "upuponly",
    "3.5mwitmodules",
    "noitcapacity20mw",
    "upto5kwfor2racks",
    "morethan25kwperrack",
    "itload1mva",
    "itload8mwperrack",
    "8mwhit",
    "maximumdensityperrack25kw+",
    "upto20kwpercabinetexcludingpower",
    "3mw+9mwplanned",
    "20kwperrack",
    "itpower1,250mw",
    "itpower5mw(kilowatts)",
    "2x3mwit",
    "linevoltage3kv",
    "mwit",
    "blocka:9mwitperfloor",
    "planned8mwitcurrent",
    "upto3.2kwperrackor4.5kw",
    "minimumitload:8mw",
    "upto9kwperrack(at50%)",
    "upto3.14.1kwperrack",
  ],
)
def test_unbounded_or_wrong_role(line):
  assert parse(line) is None


def test_readable_units_alone_do_not_mean_megawatts():
  def candidate(raw, offset=0):
    marks = [
      Mark(i * 6 + (offset if i > 7 else 0), 1, i * 6 + 5 + (offset if i > 7 else 0), 10, x) for i, x in enumerate(raw)
    ]
    line = next(iter(rows(marks)))
    return marks, Cell(line.text, line.bounds(0, len(line.text)))

  marks, cell = candidate("ITload:10MW")
  assert confirm(marks, cell, parse(cell.text)) == "ITload:10MW"
  for raw, size in [("ITload:10mW", 0), ("ITload:10MW", 2), ("itload:10MW", 0)]:
    marks, cell = candidate(raw, size)
    with pytest.raises(Incomplete):
      confirm(marks, cell, parse(cell.text))
  assert context(cell, [(Cell("excluding", (0, 12, 44, 21)), False)]) == "following_qualifier"


def test_conflicts_and_unread_competitors():
  def unit(s):
    return dict(status="pass", values=parse(s))

  p = unit("upto10kwperrack")
  q = unit("upto9kwpercabinet")
  r = unit("plannedrackdensityupto15kw")
  accepted, held = combine([p, q, r])
  assert len(accepted) == len(held) == 1 and accepted[0]["values"]["phase"] == "planned"
  assert len(combine([p, p])[0]) == 1
  assert combine([p, dict(p, status="indeterminate")])[0] == []
  assert len(combine([unit("blocka:27mwit"), unit("blockb:27mwit")])[0]) == 2
  assert len(combine([unit("currentitload:3mw"), unit("futureitload:3mw")])[0]) == 2


def test_missing_optical_evidence():
  x = parse("upto15kwperrack")
  entry = dict(
    values=x,
    status="pass",
    page=1,
    primary=dict(text="a"),
    secondary=dict(text="a"),
    printed="p",
    optical=dict(text="a", match=True),
    reason=None,
  )
  row = dict(values=x, observations=[0], scope=["rack", "cabinet", "unspecified"])
  doc = dict(sha="s", record=dict(pages=1, observations=[entry]))
  assert link.evidence(doc, row)["source"] == "s"
  broken = deepcopy(doc)
  broken["record"]["observations"][0]["optical"]["match"] = False
  with pytest.raises(ValueError):
    link.evidence(broken, row)
