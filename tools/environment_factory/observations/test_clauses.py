from __future__ import annotations
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clauses as rx  # noqa:E402
from pdf_geometry import rows, Mark, Incomplete  # noqa:E402
from cells import Cell  # noqa:E402


def c(text, x=10, y=0, width=0):
  return Cell(text, (x, y, x + (width or 4 * len(text)), y + 10))


@pytest.mark.parametrize(
  "s",
  [
    "20mwcriticalitload",
    "20mwofcriticalitload",
    "totalcriticalitload:20mw",
    "maximumclientitloadof20mw",
    "powercapacityforitequipment:20mw",
    "20mwitpower",
  ],
)
def test_closed_declaration(s):
  label, value = rx.sentence(s)
  assert label and value["upper_w"] == [20500000, 1]


@pytest.mark.parametrize(
  "s",
  [
    "criticalitload:-20mw",
    "-12mwitpower",
    "itload20mw/rack",
    "20mwperbuildingitpower",
    "3mwcriticalitloadand23mwother",
    "no20mwcriticalitload",
    "1.5mwitload+200kw",
    "20mwofpower",
    "3000kwfacilityload",
    "upsrating1mw",
    "200kvitload",
    "itpowerupto10mwperrack",
    "itpoweronlyallow1mw",
    "itpower200mw(transient)",
  ],
)
def test_truncated_negated_or_uncertain(s):
  with pytest.raises(Incomplete):
    rx.sentence(s)


def test_wrapped_scope_and_competitors():
  start = (c("1.5mwcritical", 18, 19), True)
  tail = (c("itload", 18, 32), False)
  got, issues = rx.clauses([(c("hall17"), False), start, tail])
  assert len(got) == 1 and got[0].value["scope"] == "printed/hall17" and len(got[0].anchors()) == 3
  assert not rx.clauses([start, (tail[0], True)])[0]
  assert not rx.clauses([start, tail, (c("perrack", 18, 45), False)])[0]
  assert not rx.clauses([start, (c("itload", 115, 32), False)])[0]
  assert not rx.clauses([(c("not", -8, 19), False), start, tail])[0]
  assert not rx.clauses([start, tail, (c("itpower", 19, 33), False)])[0]
  assert not rx.clauses([(c("example"), False), (c("10mwitload", 10, 13), False)])[0]


def test_detached_bullet_and_token_boundaries():
  line = [Mark(0, 0, 3, 9, "•")] + [Mark(13 + i * 5, 0, 17 + i * 5, 9, x) for i, x in enumerate("10MWITload")]
  boxes = rx.blocks(rows(line))
  assert len(boxes) == 1 and boxes[0][1] and boxes[0][0].text == "10mwitload"
  assert rx.clauses(boxes)[0]


def test_paired_columns_only_on_matching_grid():
  cells = [
    c("ab-10", 100, 0),
    c("yz-11", 190, 0),
    c("powerrating", 10, 38),
    c("powerconsumption", 10, 90),
    c("(average/maximum)", 10, 101),
    c("40w/61w", 100, 90),
    c("32w/75w", 190, 90),
  ]
  strokes = [(y, a, b) for y in (85, 116) for a, b in ((5, 95), (95, 185), (185, 275))]
  values, _ = rx.power_cells(cells, strokes)
  assert len(values) == 2 and [v.value["max_w"] for v in values] == [[61, 1], [75, 1]]
  assert not rx.power_cells(cells, strokes[:-1])[0]
  assert not rx.power_cells(cells[:-1], strokes)[0]
  assert not rx.power_cells(cells + [c("db-34", 100, 15)], strokes)[0]
  assert not rx.power_cells(cells[:-1] + [c("78w/64w", 190, 90)], strokes)[0]
  assert not rx.power_cells(cells[:4] + cells[5:], strokes)[0]
