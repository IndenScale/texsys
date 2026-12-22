"""Reject competing scopes, crops and model aliases before any sizing is permitted."""

from __future__ import annotations
from pathlib import Path
from fractions import Fraction as F
from dataclasses import replace
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dual_evidence as audit  # noqa:E402
import published_fields as p  # noqa:E402
from pdf_geometry import Mark, Incomplete  # noqa:E402
from cells import Cell  # noqa:E402


def loc(text, x=0, y=0, width=None):
  return Cell(text, (x, y, x + (len(text) * 4 if width is None else width), y + 10))


def letters(text, y=0):
  return [Mark(i * 4, y, i * 4 + 4, y + 10, s) for i, s in enumerate(text)]


@pytest.mark.parametrize(
  "text",
  [
    "11.5–10mw",
    "1,00kw",
    "-2.1mw",
    "+600kw",
    "≥3mw",
    "60kw/box",
    "650kva",
    "300",
    "25kw(kva)",
    "200mw(75mwperpod)",
    "upto2to4mw",
    "2mw(upper)",
    "0.00kw",
    "1.2mw(51%liquid)",
  ],
)
def test_reject_ambiguous_values(text):
  with pytest.raises(Incomplete):
    p.power(text)


def test_power_resolution_and_scaling():
  assert p.power("12.60mw")["upper_w"] == [12605000, 1]
  assert p.power("1,500.4kw")["upper_w"] == [1500450, 1]
  assert p.power("1000kwto2.2mw")["upper_w"] == [2250000, 1]
  assert p.power("2mw(100kwperpod)")["scope"] == "including_pods"
  assert p.power("upto25", "mw")["role"] == "explicit_limit"
  assert p.power("14mw")["study_kw"] != p.power("14.00mw")["study_kw"]
  with pytest.raises(Incomplete):
    p.power("2kwto2mw", "mw")
  assert p.power("1.00kw")["study_kw"] == 2


def test_sign_is_not_punctuation():
  for text in ("itload-2mw", "itload:−12kw", "itpower:-15kw", "itcapacity+200kw"):
    assert not p.extract([loc(text)])[0]
  assert p.extract([loc("itload:1mw")])[0][0].value["study_kw"] == 1500
  assert p.extract([loc("itload"), loc("-1kw", 67)])[0] == []


def test_unit_case_and_overlap():
  for text in ("1mW", "1mw", "1.3mW", "ITpower(mW)"):
    with pytest.raises(Incomplete, match="milliwatt"):
      audit.verify_power_unit(letters(text), loc(text.lower()))
  audit.verify_power_unit(letters("1MW"), loc("1mw"))
  with pytest.raises(Incomplete):
    audit.verify_power_unit(letters("1MW") + letters("1mw"), loc("1mw"))


def test_axis_conflicts_and_tail():
  key = loc("itload")
  value = loc("2mw", 70)
  assert len(p.extract([key, value])[0]) == 1
  for more in (loc("3kw", 0, 15), loc("perrack", 90), loc("/kw", 92), loc("+", 90), loc("to", 90), loc("2kw", 100)):
    assert not p.extract([key, value, more])[0]
  assert not p.extract([key, loc("2mw", 0, 15), loc("3mw", 0, 28)])[0]
  assert len(p.extract([key, loc("2mw(greenfield)", 0, 16), loc("1mw(retrofit)", 0, 28)])[0]) == 2
  assert not p.extract([key, loc("3mw", 0, 16), loc("watts", -25, 16)])[0]


def example():
  return [
    loc("model"),
    loc("ab-010", 100, 0, 20),
    loc("ab-011", 160, 0, 20),
    loc("typical/maxpower3", 0, 100),
    loc("34w/140w", 94, 100),
    loc("50w/160w", 154, 100),
  ]


def test_watts_are_bound_to_header():
  a = example()
  raw, errors = p.extract(a)
  assert len(raw) == 2 and not errors
  assert raw[1].value["model"] == "ab-011" and raw[1].value["max_w"] == [160, 1]
  assert not p.extract(a[:-1])[0]
  assert not p.extract(a[:-1] + [loc("40w/180w", 142, 100)])[0]
  assert not p.extract(a[:-1] + [loc("150w/30w", 154, 100)])[0]
  assert not p.extract(a[:-1] + [loc("60w/180w(poeon)", 154, 100)])[0]
  assert not p.extract(a[:-1] + [loc("68.8db(a)", 154, 100)])[0]
  assert not p.extract([*a, loc("model", 0, 15)])[0]


def test_merged_header_requires_consistent_strokes():
  cells = example()[:-2] + [loc("34w/140w", 124, 100)]
  lines = [(y, x, u) for y in (95, 115) for x, u in ((0, 80), (80, 200))]
  raw, errors = p.extract(cells, lines)
  assert len(raw) == 2 and not errors and all(a.value["span"] == 2 for a in raw)
  assert not p.extract(cells, lines[:-1])[0]
  assert not p.extract(cells, [*lines[:-1], (115, 80, 180)])[0]


def test_footnote_is_not_an_ordering_suffix():
  marks = letters("AB-0011")
  assert audit.model_id(marks, loc("ab-0011")) == "AB-0011"
  with pytest.raises(Incomplete, match="suffix"):
    audit.model_id([*marks[:-1], replace(marks[-1], bottom=6.7)], loc("ab-0011"))


def test_mass_is_optional_and_independent():
  grams = p.mass("20kg(44.1lbs)")
  assert F(*grams["low_g"]) < 20000 < F(*grams["upper_g"])
  with pytest.raises(Incomplete, match="weight_conflict"):
    p.mass("20.0kg(35lb)")
  a = p.extract(example())[0][0]
  b = replace(
    a,
    value=dict(a.value, weight_status="read", weight=grams),
    witnesses=(*a.witnesses, loc("weight", 0, 140), loc("20kg(44.1lbs)", 90, 140)),
  )
  found, n = audit.match([a], [b])
  assert not n and "weight" not in found[0][0].value and found[0][0].value["weight_status"] == "decoder_disagreement"
  assert audit.match([a, a], [a])[0] == []
  assert not audit.match([a], [replace(b, reading=loc("34w/140w", 75, 100))])[0]


def test_missing_visibility_cannot_issue(tmp_path):
  item = p.extract([loc("itload:2mw")])[0][0]
  raw = letters("ITLoad:2MW")
  r = audit.record(item, item, 1, {}, tmp_path / "none", raw, raw, False)
  assert r["status"] == "indeterminate"
