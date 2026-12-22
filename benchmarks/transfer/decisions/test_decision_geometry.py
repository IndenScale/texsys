"""Check the compressed design domains against the archived public judges, including switches at one watt."""

from random import Random
from itertools import product
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_archive as a  # noqa:E402
import layout_decisions as layout  # noqa:E402
import joint_decisions as joint  # noqa:E402
from transfer_flow import inspect  # noqa:E402


def test_minimum_width_and_gap_admit_no_empty_sheet_cells():
  f = dict(frame=[16, 16], inset_um=[1100, 1100], forbidden=[[[-15, 15, -15, 15]] for _ in range(4)])
  rule = dict(family="clearcut", field="keyboard", observed=f, study=a.cut_limit.TERMS)
  a.cut_limit.validate(rule)
  g = layout.allocation(f)
  layout.compare_grid(g, f)
  assert g[0, 116, 131] == 0 and g[0, 116, 132] == 172 + 1024 * 92
  assert all((line == g[0]).all() for line in g)
  assert a.cut_limit.assess(rule, [0, 16, 0, 172, 92])[1]["value"] == 172 * 92
  assert not a.cut_limit.assess(rule, [0, 16, 0, 171, 92])[1]
  assert not a.cut_limit.assess(rule, [0, 15, 0, 172, 92])[1]
  earlier = layout.shape(g)
  f["inset_um"] = [1101] * 2
  newer = layout.allocation(f)
  assert earlier == layout.shape(newer)
  f["forbidden"][2] = [[-15, 15, -15, 16]]
  assert earlier != layout.shape(layout.allocation(f))
  with pytest.raises(ValueError):
    layout.compare_grid(g, f)


def test_weak_order_respects_ties_and_infeasible_values():
  assert layout.ordinal([6, 10, None, 6, 8]) == layout.ordinal([4, 7, None, 4, 6]) == [0, 2, None, 0, 1]
  assert layout.ordinal([6, 8, 10]) != layout.ordinal([4, 4, 6])
  assert layout.ordinal([6, None, 10]) != layout.ordinal([6, 12, 10])


def rule(load, watts):
  table = dict(
    lagging_pf_pct=95,
    maximum_per_zone=48,
    options=[[300000 * i, 275000 * i, g] for i, g in enumerate((830000, 1440000, 2680000, 3120000), 1)],
    pairs=["AB", "BC", "CA"],
    portions=[12, 10, 8],
  )
  return dict(
    study=table,
    family="auxiliary",
    field="aidc",
    observed=dict(
      policy=a.coupled_limit.POLICY,
      rated_w=[load - 1, 1],
      half_step_w=[1, 1],
      stress_w=load,
      heat_kw=(load + 999) // 1000,
      coolers=[[1, 1, 0, watts, 1]],
      reference=[1, 1],
      parents=["sha256:" + k * 64 for k in ("a", "b")],
    ),
  )


@pytest.mark.parametrize(
  "load,pump",
  [(540000, 10000), (540001, 10000), (675000, 275001), (12652345, 494452), (45500000, 1100000), (52000000, 1100001)],
)
def test_exact_cabinet_thresholds_at_isolation(load, pump):
  r = rule(load, pump)
  a.coupled_limit.validate(r)
  rng = Random(load + pump)
  stock, base, rows = joint.normalized(r)
  _, extra, block, _ = rows[0]
  for link in range(3):
    m = joint.threshold(stock, base, extra, block, link)
    general, uniform, equal = joint.cheapest(m, stock)
    for idx in range(18):
      i, j, k = rng.randrange(192), rng.randrange(192), rng.randrange(4)
      n = int(m[k, i, j])
      for count in {min(48, n), max(1, n - 1)}:
        bank = joint.decode(i, j, k, count)
        action = [1, link + 1, *bank]
        result = a.coupled_limit.assess(r, action)[1]
        assert bool(result) == joint.value_at(m, bank) == (count >= n)
        assert bool(result) == bool(a.coupled_bound.calculate(r, dict(plan=action)))
        if idx == 0:
          assert bool(result) == inspect(load, r["study"]["options"], bank, pump, link)["pass_all"]
    if general:
      assert general[0] <= uniform[0] <= equal[0]
      for value, v in (general, uniform, equal):
        assert a.coupled_limit.assess(r, [1, link + 1, *v])[1]["value"] == value + 1
    else:
      assert uniform is None and equal is None
    actual = []
    for model, qty in product(range(1, 5), range(1, 49)):
      score = a.coupled_limit.assess(r, [1, link + 1, *([model, qty] * 3)])[1]
      if score:
        actual.append(score["value"] - 1)
    assert (min(actual) if actual else None) == (equal[0] if equal else None)


def test_forced_outage_changes_without_a_new_design_or_label():
  r = rule(540000, 10000)
  r2 = rule(540001, 10000)

  def grid(rule):
    stock, base, rows = joint.normalized(rule)
    return joint.threshold(stock, base, *rows[0][1:3], 0)

  a0 = grid(r)
  a1 = grid(r2)
  witness = joint.separator(a0, a1)
  assert witness and joint.value_at(a0, witness) != joint.value_at(a1, witness)
  assert joint.separator(a0, a0) is None
  assert [bool(a.coupled_limit.assess(z, [1, 1, *witness])[1]) for z in (r, r2)] == [True, False]
  for name in ("clearcut", "auxiliary"):
    assert a.methods.run(name, "blind", None)[0] == a.methods.run(name, "blind", {"invalid": True})[0]
