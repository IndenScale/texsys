from pathlib import Path
from copy import deepcopy
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registered_study as study  # noqa:E402
from traced import material, Driver, approvals, stage, lib  # noqa:E402


def grid(count):
  return dict(
    matrix=[count, 6],
    ticks_per_u=8,
    variants=[[[r, c, 4 + 8 * c, 4 + 8 * r, 8, 8] for r in range(count) for c in range(6)]],
  )


def test_existing_solver_and_independent_switch_faults():
  f = grid(5)
  rule = study.recipe(f)
  m, t, c = study.solve(rule)
  assert study.proof.prove(rule, t) == m["value"]
  assert m["tests"]["reference_opens"] == 30 and m["tests"]["reference_transpositions"] == 435
  assert not m["tests"]["reference_collisions"] and m["tests"]["alias_collisions"] > 0
  assert study.proof.calculate(rule, c["alternative"]) > m["value"]
  for _, choice in study.faults.perturb(dict(choices=c)):
    assert study.faults.simulate(f, choice)["admitted"] == (study.proof.calculate(rule, choice) is not None)
  bad = deepcopy(rule)
  bad["observed"]["variants"][0].pop()
  with pytest.raises((ValueError, lib.Outside)):
    study.proof.prove(bad, t)


def test_source_change_rebuild_preserves_evaluator(tmp_path):
  def issued(n, stamp):
    return material(study.SCOPE["family"], "source" + str(n), "declared", grid(n), "pin", dict(board=stamp))

  before = {"one": issued(3, "A"), "two": issued(4, "B")}
  after = dict(before, two=issued(4, "B2"))
  engine = Driver(study, approvals(dict(before, changed=after["two"])))
  version = study.traced.policy(engine)
  stage(before, tmp_path / "old")
  stage(after, tmp_path / "new")
  first = engine.build(tmp_path / "old", tmp_path / "first", version)
  second = engine.build(tmp_path / "new", tmp_path / "second", version, (tmp_path / "first", first["content"]))
  control = engine.build(tmp_path / "new", tmp_path / "control", version)
  assert second["cached"] == 1 and first["content"] != second["content"] == control["content"]
  assert first["records"] == second["records"] == 2
  with pytest.raises(lib.Outside):
    engine.observe(issued(4, "C"))
