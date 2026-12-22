"""Verify global blind bounds on small product spaces, including ties, impossible cases and shifted inputs."""

from itertools import product
from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blind_design import Limit, Study, solve, band  # noqa:E402


def target(lower, upper):
  return Study(
    ("a", "b"), (4, 6), (1, 3), (Limit("capacity", "u", (1, 2), upper), Limit("demand", "u", (-1, -2), -lower))
  )


def test_common_policy_and_increment():
  shared = [target(1, 6), target(5, 7), target(7, 8), target(6, 9)]
  answer = solve(shared)
  assert answer["value"] == 3
  extra = solve([*shared, target(6, 6)])
  assert extra["value"] == 4 and extra["choice"] == [0, 3]
  assert solve([target(19, 10)])["value"] == 0
  assert band(target(1, 6), 1, 0).admits([1, 0])
  assert not band(target(1, 6), 1, 50).admits([2, 0])
  with pytest.raises(ValueError):
    solve([])
  with pytest.raises(ValueError):
    solve([target(0, 10), Study(("a",), (2,), (1,), (Limit("x", "u", (1,), 1),))])
  with pytest.raises(ValueError):
    band(target(1, 6), True, 0)


def test_against_cartesian_product():
  rnd = Random(29)
  for _ in range(24):
    pool = [target(rnd.randint(0, 15), rnd.randint(0, 16)) for _ in range(rnd.randint(1, 14))]
    for fee in (None, 0, 5):
      batch = [band(t, rnd.randint(1, 20), fee) for t in pool]
      result = solve(batch)
      expected = max((sum(one.admits(x) for one in batch), -sum(x)) for x in product(range(5), range(7)))
      assert (result["value"], -result["secondary"]) == expected
