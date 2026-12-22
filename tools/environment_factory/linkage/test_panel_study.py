from copy import deepcopy
from itertools import product
from pathlib import Path
import sys
import random

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel_study as s  # noqa:E402
from traced import lib, material, approvals, stage, Driver  # noqa:E402

ANGLED = ["1"] * 13 + ["3fff"]


def facts(rows):
  return dict(cols=max(int(k, 16).bit_length() for k in rows), pitch_mm=5, rows=rows)


def outcome(rule, plan):
  rows, q = s.kernel.assess(rule, plan)
  score = s.proof.calculate(rule, {"plan": plan})
  assert score == (q["value"] if q else None)
  return {c["rule"] for c in rows if c["status"] != "pass"}, score


def test_optimum_has_real_nesting_and_box_is_a_valid_alternative():
  rule = s.recipe(facts(ANGLED))
  report, ticket, controls = s.solve(rule)
  assert report["value"] == 82 * 87 and report["box"][0] == 82 * 152
  assert s.proof.prove(rule, ticket) == report["value"]
  assert outcome(rule, [2, 0, -1, 82, 87]) == (set(), 7134)
  assert outcome(rule, [0, 0, -14, 82, 152]) == (set(), 12464)
  assert outcome(rule, [2, 0, -1, 82, 86]) == ({"trim_y"}, None)
  assert outcome(rule, [2, 0, -1, 81, 87]) == ({"trim_x"}, None)
  assert outcome(rule, [0, 0, 0, 82, 87]) == ({"intersection"}, None)
  assert outcome(rule, [2, 0, -1, 421, 421]) == ({"short"}, None)
  assert outcome(rule, [2, 0, -1, 581, 87]) == ({"long"}, None)
  assert outcome(rule, [2, 0, -1, 580, 420]) == (set(), 243600)
  assert len(controls) >= 18


def test_no_pair_and_lower_sheet_bound():
  with pytest.raises(lib.Outside, match="no_pair"):
    s.solve(s.recipe(facts(["f" * 25] * 100)))
  d = s.recipe(facts(["1"]))
  assert s.solve(d)[0]["value"] == 2500
  assert outcome(d, [0, 1, 0, 49, 51]) == ({"short"}, None)
  assert outcome(d, [0, 1, 0, 50, 50]) == (set(), 2500)


@pytest.mark.parametrize("rows", [[], ["0"], ["A"], ["1 ", "1"], ["00", "1"], ["5"], ["1"] * 133, ["f" * 34], ["0x2"]])
def test_malformed_envelope(rows):
  with pytest.raises(lib.Outside):
    s.recipe(dict(rows=rows, pitch_mm=5, cols=3))


@pytest.mark.parametrize(
  "p",
  [
    [True, 0, 1, 50, 50],
    [0, 1, 0, 50, 50.0, 5],
    [0, 0, 1, 50, 50.0],
    [4, 10, 20, 50, 50],
    [],
    [0, 0, -1000, 580, 420],
    [0, 1, 0, 0, 50],
  ],
)
def test_invalid_submission(p):
  rule = s.recipe(facts(["1"]))
  with pytest.raises(lib.qualified.Rejected):
    s.kernel.assess(rule, p)
  assert s.proof.calculate(rule, dict(plan=p)) is None


def test_bruteforce_rotated_translates():
  rng = random.Random(117203)
  for _ in range(12):
    rows = [format(rng.randint(1, 31), "x") for _ in range(4)] + ["1f"]
    rule = s.recipe(facts(rows))
    s.solve(rule)
    fixed = {(x, y) for y, v in enumerate(rows) for x in range(5) if int(v, 16) & (1 << x)}
    current = fixed
    expected = 10**8
    for q in range(4):
      for dx, dy in product(range(-6, 7), repeat=2):
        moved = {(x + dx, y + dy) for x, y in current}
        all_cells = moved | fixed
        ext = [max(t) - min(t) + 1 for t in zip(*all_cells, strict=True)]
        a, b = [max(50, 12 + 5 * z) for z in ext]
        failures, price = outcome(rule, [q, dx, dy, a, b])
        assert bool(failures) == bool(moved & fixed)
        if price:
          expected = min(expected, price)
      current = {(4 - y, x) for x, y in current}
    assert s.proof.solve(rule)[0]["value"] == expected


def test_changed_geometry_and_price_invalidate_witness():
  original = s.recipe(facts(ANGLED))
  changed = s.recipe(facts(["3fff"] * 14))
  first, t1, _ = s.solve(original)
  second, t2, _ = s.solve(changed)
  assert first["form"] != second["form"]
  assert t1["value"] < t2["value"] and outcome(changed, first["plan"])[1] is None
  for alteration in [dict(t1, value=100), dict(t1, placements=t1["placements"] + 1), t2]:
    with pytest.raises(ValueError):
      s.proof.prove(original, alteration)
  fake = deepcopy(changed)
  fake["study"] = dict(fake["study"], short_limit_mm=580)
  with pytest.raises(lib.Outside):
    s.kernel.validate(fake)


def test_scoped_cache_content_and_rebuild(tmp_path):
  def words(rows):
    return material("twinpanel", lib.fingerprint(rows), "board", facts(rows), "pinned", {"rings": 1})

  items = {"a": words(ANGLED), "b": words(["1"])}
  a = Driver(s, approvals(items))
  with pytest.raises(lib.Outside):
    a.observe(items["a"] + b" ")
  old, new = tmp_path / "old", tmp_path / "new"
  stage({"a": items["a"]}, old)
  stage(items, new)
  engine = s.traced.policy(a)
  one = a.build(old, tmp_path / "initial", engine)
  r = a.build(new, tmp_path / "updated", engine, (tmp_path / "initial", one["content"]))
  clean = a.build(new, tmp_path / "rebuild", engine)
  assert r["cached"] == 1 and r["content"] == clean["content"] != one["content"] and clean["records"] == 2
  rogue = Driver(s, approvals({"b": items["b"]}))
  with pytest.raises(ValueError):
    rogue.trusted(tmp_path / "updated", clean["content"])
  with pytest.raises(ValueError):
    stage({"a": words(["1", "3"])}, old)
