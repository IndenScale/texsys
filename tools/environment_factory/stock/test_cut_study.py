from __future__ import annotations
from copy import deepcopy
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cut_study as st  # noqa:E402
from traced import Driver, stage, material, approvals, lib  # noqa:E402


def square(edge=16, margin=1100):
  return dict(
    frame=[edge, edge],
    inset_um=[margin, margin],
    forbidden=[[[1 - edge, edge - 1, 1 - edge, edge - 1]] for q in range(4)],
  )


def check(rule, plan):
  rows, q = st.kernel.assess(rule, plan)
  x = st.proof.calculate(rule, dict(plan=plan))
  assert (q["value"] if q else None) == x
  return {a["rule"] for a in rows if a["status"] != "pass"}, x


def test_solid_analytic_and_rounding():
  r = st.recipe(square())
  metrics, ticket, controls = st.solve(r)
  assert metrics["ties"] == 16 and metrics["value"] == 92 * 172
  assert st.proof.prove(r, ticket) == metrics["value"]
  assert controls["reference"] != controls["conservation"]
  assert check(r, [2, 16, 0, 172, 92]) == (set(), 172 * 92)
  assert check(r, [2, 15, 0, 172, 92]) == ({"interpart"}, None)
  assert check(r, [1, 0, -16, 92, 171]) == ({"combined_edge_y"}, None)
  assert check(r, [3, -16, 0, 171, 92]) == ({"combined_edge_x"}, None)
  assert check(r, [2, 0, 16, 420, 580]) == (set(), 420 * 580)
  assert check(r, [2, 0, 16, 421, 421]) == ({"short"}, None)
  assert check(r, [2, 0, 16, 581, 420]) == ({"long"}, None)
  assert check(r, [0, 116, 116, 420, 580])[1] is None
  for margin, dim in [(1549, 92), (1550, 91), (1551, 91)]:
    assert st.solve(st.recipe(square(margin=margin)))[0]["value"] == dim * (dim + 80)
  assert st.solve(st.recipe(square(3)))[0]["value"] == 2500


def test_asymmetric_inclusive_and_disjoint():
  f = dict(
    frame=[8, 13],
    inset_um=[1200, 2450],
    forbidden=[[[-12, 12, -7, 7]], [[-7, 5, -12, -1, 1, 7], [6, 12, -12, 7]], [[-12, 12, -7, 7]], [[-7, 12, -12, 7]]],
  )
  r = st.recipe(f)
  for q in range(4):
    for x in [-13, -12, -1, 0, 1, 7, 8]:
      for y in [-13, -8, -7, 5, 6, 12, 13]:
        if q % 2:
          bad = -12 <= x <= 7 and -7 <= y <= 12 and not (q == 1 and y <= 5 and x == 0)
        else:
          bad = -7 <= x <= 7 and -12 <= y <= 12
        assert (check(r, [q, x, y, 580, 420])[1] is None) == bad
  a, t, _ = st.solve(r)
  changed = deepcopy(f)
  changed["forbidden"][1] = changed["forbidden"][3]
  b = st.recipe(changed)
  assert a["form"] != st.solve(b)[0]["form"]
  with pytest.raises(ValueError):
    st.proof.prove(b, t)
  with pytest.raises(ValueError):
    st.proof.prove(r, dict(t, placements=t["placements"] + 1))


def test_large_empty_and_boundary_clipping():
  for e in (127, 132):
    r = st.recipe(square(e))
    assert st.scan(*st.proof.key(r["observed"])) is None
    with pytest.raises(lib.Outside, match="no_pair"):
      st.solve(r)
  assert not st.exclusion([[-131, -118, -12, 2], [-116, 116, -131, -117, 117, 131]]).any()
  assert st.exclusion([[-131, 131, -131, 131]]).all()


@pytest.mark.parametrize(
  "invalid",
  [
    [],
    [[0, 0, -16, 15]],
    [[0, 0, -15, 16]],
    [[0, 0, 0, 2], [0, 2, -1, 1]],
    [[-1, 0, 0, 1], [1, 2, 0, 1]],
    [[0, 2, -1, 2, 3, 4]],
    [[False, 2, -15, 15]],
    [[0, 2, 3, 2]],
    [[0, 1, 0]],
  ],
)
def test_malformed_or_missing_exclusion(invalid):
  f = square()
  f["forbidden"][0] = invalid
  with pytest.raises(lib.Outside):
    st.recipe(f)


def test_changed_reader_and_forged_submission(tmp_path):
  old, new = square(), square(margin=3000)

  def raw(shape):
    return material("clearcut", "specimen", "clearance", shape, "pinned", dict(view="bound"))

  items = {"a": raw(old), "b": raw(square(10))}
  fresh = dict(items, a=raw(new))
  d = Driver(st, approvals({"old": items["a"], **fresh}))
  with pytest.raises(lib.Outside):
    d.observe(raw(square(12)))
  with pytest.raises(lib.Outside):
    st.recipe(dict(old, inset_um=[0, 1]))
  with pytest.raises(lib.Outside):
    st.recipe(dict(old, forbidden=old["forbidden"][:3]))
  for c in ([True, 1, 1, 400, 200], [4, 1, 2, 400, 200], [0, -117, 0, 580, 420], [], [0, 16, 0, 172, 92.0]):
    with pytest.raises(lib.qualified.Rejected):
      st.kernel.assess(st.recipe(old), c)
    assert st.proof.calculate(st.recipe(old), dict(plan=c)) is None
  stage(items, tmp_path / "before")
  stage(fresh, tmp_path / "after")
  pin = st.traced.policy(d)
  a = d.build(tmp_path / "before", tmp_path / "one", pin)
  b = d.build(tmp_path / "after", tmp_path / "two", pin, (tmp_path / "one", a["content"]))
  c = d.build(tmp_path / "after", tmp_path / "clean", pin)
  assert b["cached"] == 1 and b["content"] == c["content"] != a["content"]
