"""Scope, dimensional conservation, new grammar, identity, failure and evaluator invalidation controls."""

from __future__ import annotations
from copy import deepcopy
from pathlib import Path
import sys
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scoped  # noqa:E402
from scoped import lots, balances, parts, scoped_inventory as inventory, paragraphs, Outside  # noqa:E402

sys.path.insert(0, str(HERE.parents[2] / "benchmarks/transfer"))
import observation as presentation  # noqa:E402

PAGE = b"""<main><dt>Capacity</dt><dd>28 MW</dd><h3>Project description</h3>
<section><p>The fuel plant would include a total of twelve (12) diesel-fired generator sets that would be
used exclusively to provide up to 28 megawatts of backup emergency generation at a Data Center.</p>
<p>Ten (10) of the generators would each have a capacity of 3 MW. Two (2) generators would each have a capacity of 1 MW.</p></section></main>"""
CELL = "Operation of 12 emergency standby generators. Total thermal input of 32 MWth. 10 x 3 MWth = 30 MWth. 2 x 1 MWth engines. Total = 32 MWth"
MEMO = "The installation comprises 12 standby generators with a total thermal input of 32 MWth."


def table():
  rows = [
    ["Table S1.1 activities", None, None],
    ["Activity reference", "Class", "Description of specified activity"],
    ["AR7", "active", CELL],
    ["Activity reference", "Directly associated activity", None],
    ["AR9", "Storage and access", None],
  ]
  rect = [[(x * 100, i * 30, (x + 1) * 100, i * 30 + 30) for x in range(3)] for i in range(5)]
  rect[3] = [(0, 90, 100, 120), (100, 90, 300, 120), None]
  return rows, rect


def test_sections():
  rows, boxes = table()
  assert parts.scope(rows, boxes, inventory.ACTIVITIES) == ([(2, 2)], (3, 1), [4])
  assert inventory.one_scope([CELL], [["Surface drainage for generators"]]) == CELL
  with pytest.raises(Outside):
    inventory.one_scope([CELL, CELL], [])


@pytest.mark.parametrize("kind", ["extra", "boundary", "conflict", "unknown", "id", "columns", "missing"])
def test_table_rejection(kind):
  rows, boxes = table()
  if kind == "extra":
    rows[3][2] = "three more generators"
  if kind == "boundary":
    boxes[3][1] = (100, 90, 200, 120)
  if kind == "conflict":
    boxes[2][2] = (99, 60, 300, 90)
  if kind == "unknown":
    rows[3][1] = "Other"
  if kind == "id":
    rows[4][0] = "AR 7"
  if kind == "columns":
    rows[1][1] = rows[1][2]
  if kind == "missing":
    rows[2][2] = None
  with pytest.raises(Outside):
    parts.scope(rows, boxes, inventory.ACTIVITIES)


@pytest.mark.parametrize(
  "s",
  [
    "Operation of emergency generators",
    "3 × 0.2 MWth",
    "Two life safety generators",
    "Nine generator sets",
    "12 back-up generators",
    "4 MVA",
    "These generators are excluded.",
  ],
)
def test_rival_activity(s):
  with pytest.raises(Outside):
    inventory.one_scope([CELL], [[s]])


def test_algebra():
  assert inventory.thermal(CELL, MEMO, MEMO)[0] == dict(boundary="thermal_input", tiers=[[2, 1000], [10, 3000]])
  assert paragraphs.electrical(PAGE)[0] == dict(boundary="electrical_output", tiers=[[2, 1000], [10, 3000]])
  assert inventory.thermal(CELL.upper(), MEMO, MEMO)[1]["compared"]["arithmetic"]["kw"] == 32000
  for kw, scale in [(32001, 0), (32001, 1), (31999, 0)]:
    with pytest.raises(Outside):
      balances.Claim("thermal_input", "sum", kw, scale).check("thermal_input", 32000)
  balances.Claim("thermal_input", "sum", 32001, 2).check("thermal_input", 32000)
  with pytest.raises(Outside):
    balances.Claim("thermal_input", "sum", 32000).check("electrical_output", 32000)
  with pytest.raises(Outside):
    balances.close(
      [("a", "thermal_input", 4, 20, None), ("b", "thermal_input", 1, 15, None)],
      [5],
      [balances.Claim("thermal_input", "sum", 95)],
    )


@pytest.mark.parametrize(
  "old,new",
  [
    ("30 MWth", "33 MWth"),
    ("32 MWth.", "31 MWth."),
    ("= 32 MWth", "= 30 MWth"),
    ("= 32 MWth", "= 32 mWth"),
    ("10 x", "over 10 x"),
    ("10 x", "up to: 10 x"),
    ("12 emergency", "13 emergency"),
  ],
)
def test_equations_cannot_supply_an_inventory(old, new):
  with pytest.raises(Outside):
    inventory.thermal(CELL.replace(old, new), MEMO, MEMO)


@pytest.mark.parametrize(
  "s",
  [
    "These units are excluded.",
    "The generator sets and pumps have been excluded.",
    "The cooling towers are present. The generators are excluded.",
    "Two pumps are present. They have been excluded together with the generators.",
    "Generators are excluded due to the presence of pumps.",
    "The schedule is indicative.",
    "The figures have expired.",
  ],
)
def test_scope(s):
  with pytest.raises(Outside):
    inventory.thermal(CELL, MEMO, s)
  assert inventory.thermal(CELL, MEMO, "Two compressors are additionally present. These have been excluded.")[0][
    "tiers"
  ]


def test_thermal_unit_confirmation():
  memo = "The emergency combustion activity comprises 18 diesel fuelled standby generators. Each generator has a thermal input of 2 MW. Total combustion capacity on site is 36 MWth."
  header = "Operation of emergency standby generators: 18 x 2 MWth engines"
  assert inventory.thermal(header, memo, "")[0]["tiers"] == [[18, 2000]]
  for note in [memo.replace("2 MW", "3 MW"), memo.replace("18", "17"), memo.replace("MW.", "MVA."), ""]:
    with pytest.raises(Outside):
      inventory.thermal(header, note, "")


@pytest.mark.parametrize(
  "old,new",
  [
    (b"3 MW", b"3 MWth"),
    (b"Two (2)", b"Two (3)"),
    (b"Two (2)", b"Four (4)"),
    (b"1 MW", b"2 mW"),
    (b"1 MW", b"up to 1 MW"),
    (b"3 MW", b"3 MVA"),
    (b"3 MW", b"51 MW"),
    (b"Ten (10)", b"About ten (10)"),
    (b"28 MW", b"29 MW"),
    (b"</p>", b" The project is on hold.</p>"),
  ],
)
def test_clause_identity(old, new):
  with pytest.raises(Outside):
    paragraphs.electrical(PAGE.replace(old, new))


def test_join():
  header = "<h1>Environmental permit issued</h1>"
  ident = "EPR/AA2222BB"
  assert inventory.docket((header + "<main>" + ident + "</main>").encode()) == ident[4:]
  for body in ["", ident + "/V002", ident + " EPR/BB1111CC", "<del>" + ident + "</del>"]:
    with pytest.raises(Outside):
      inventory.docket((header + "<main>" + body + "</main>").encode())


def test_change_and_presentation(tmp_path):
  src = tmp_path / "records"
  file = src / "arbitrary" / "file"
  file.parent.mkdir(parents=True)
  file.write_bytes(PAGE)
  out = tmp_path / "release"
  row = lots.build(scoped, src, out)
  assert row["classes"] == 1
  task = next((out / "batch/release/harbor/primary/tasks").iterdir())
  record = scoped.lib.load(task / "environment/public/record.json")
  body = (task / "instruction.md").read_text()
  view = presentation.view(record, body, task.name)
  for field in ("initial", "observed", "study", "resources"):
    altered = deepcopy(record)
    altered[field]["extra"] = 1
    assert presentation.view(altered, body, task.name) != view
  for altered in [dict(record, solution=True), dict(record, origin="untracked"), dict(record, code="bad")]:
    with pytest.raises(ValueError):
      presentation.view(altered, body, task.name)
  candidate = task / "solution/design.json"
  assert lots.score(scoped, src, out, row["content"], task.name, candidate)["status"] == "pass"
  file.write_bytes(PAGE.replace(b"1 MW", b"2 MW"))
  with pytest.raises(ValueError):
    lots.score(scoped, src, out, row["content"], task.name, candidate)
  fresh = lots.build(scoped, src, tmp_path / "fresh", reuse=(out, row["content"]))
  assert fresh["classes"] == 1 and fresh["content"] != row["content"] and not fresh["cached"]
  file.write_bytes(PAGE.replace(b"1 MW", b"2 MVA"))
  assert lots.build(scoped, src, tmp_path / "conflict")["decisions"] == {"indeterminate": 1}
