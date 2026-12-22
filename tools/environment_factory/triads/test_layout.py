"""Regression cases for unbiased price order, field preservation and exact integer margins."""

from __future__ import annotations
from pathlib import Path
from copy import deepcopy
from itertools import permutations
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout as visual  # noqa:E402
from contrast import sheets, match, text, lex, find_prices  # noqa:E402


def setup():
  scale = dict(units=1, nodes=31, gpus=248, leaves=8, spines=4)
  r = sheets.corridors.recipe(dict(scale=scale, populations=[["compute_ufm", 252], ["leaf_spine", 256]]))
  return r, [
    [[3, 3, 0], [126, 126, 0], [128, 128, 0]],
    [[4, 3, 0], [126, 126, 0], [128, 128, 0]],
    [[3, 3, 0], [125, 127, 0], [129, 127, 0]],
  ]


@pytest.mark.parametrize(
  "op,x,z,delta",
  [("=", 4, 2, -2), ("=", 2, 4, -2), ("=", 2, 2, 0), ("<=", 3, 4, 1), (">=", 9, 7, 2), ("<=", 10**24 + 1, 10**24, -1)],
)
def test_slack(op, x, z, delta):
  assert visual.margin(["k", [1], x, op, z, "g"]) == delta
  with pytest.raises(ValueError):
    visual.margin(["k", [1], True, op, z, "g"])


@pytest.mark.parametrize("mode", visual.MODES)
def test_material_changes(mode):
  r, plans = setup()
  facts = visual.authorized(r, plans[:2])
  doc = visual.display(facts, mode)
  blob = text(doc).encode()
  assert visual.read(blob, mode) == facts
  assert visual.inspect(r, plans[:2], mode, blob) == "pass"
  for name, bad in visual.wrong(doc, mode):
    assert visual.inspect(r, plans[:2], mode, text(bad).encode()) in {"fail", "error"}, name
  changed = deepcopy(r)
  changed["observed"]["populations"][0][1] += 2
  assert visual.inspect(changed, plans[:2], mode, blob) == "fail"
  assert visual.inspect(r, plans[1:], mode, blob) == "fail"
  assert visual.inspect(r, plans[1::-1], mode, blob) == "fail"
  assert visual.inspect(r, plans[:2], mode, None) == "indeterminate"
  assert visual.inspect(r, plans[:2], mode, b"{") == "error"
  assert visual.inspect(r, plans[:2], mode, b"0" * 1048577) == "fail"


def test_phase_retained():
  _, plans = setup()
  source = [
    dict(
      plan=p,
      figures=dict(
        columns=sheets.COLUMNS,
        rows=[["inventory", [5, j], 10**22 + j, "<=", 10**22 + 1, "register"]],
        resources=dict(value=40 + j),
      ),
    )
    for j, p in enumerate(plans[:2])
  ]
  result = visual.display(source, "margin")
  assert result["paired_rows"][0]["A"][1] != result["paired_rows"][0]["B"][1]
  assert visual.read(text(result).encode(), "margin") == source


def test_equal_prices_do_not_qualify():
  assert match([0], 4, {6: [("pass", [2])]}, {6: [("fail", [1])]}) is None
  assert match([0], 4, {6: [("pass", [2])]}, {4: [("fail", [1])]}) is None
  assert match([0], 4, {}, {}) is None
  selected = match([0], 4, {7: [("pass", [2])]}, {6: [("fail", [1])]})
  assert selected[3] == "mixed"


def test_not_just_cost():
  r, plans = setup()
  v = plans[0]
  low = sheets.corridors.proof.calculate(r, dict(plan=v))
  n, g, b = find_prices(r, v, low, 200)
  assert n > 0
  for d, admitted in ((g, True), (b, False)):
    for y, options in d.items():
      for _, option in options:
        assert y > low and (sheets.corridors.proof.calculate(r, dict(plan=option)) is not None) == admitted
        assert len(text(option)) == len(text(v))


def test_lex():
  assert sum(lex(*p) == "mixed" for p in permutations("abc")) == 4


def test_inventory_scope():
  r, plans = setup()
  with pytest.raises(ValueError):
    visual.authorized(r, [plans[0]] * 2)
  figures = visual.authorized(r, plans[:2])
  figures[0]["figures"]["rows"][0][5] = "m"
  with pytest.raises(ValueError):
    visual.display(figures, "parallel")
  with pytest.raises(ValueError):
    visual.display(figures, "extra")
