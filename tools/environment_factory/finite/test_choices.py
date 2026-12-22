"""Compare complete decision relations with direct Cartesian products on small integer boxes."""

from itertools import product
from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from choices import Limit, Study, dot  # noqa:E402


@pytest.mark.parametrize("seed", range(8))
def test_integer_boxes(seed):
  rng = Random(seed)
  for _ in range(45):
    n = rng.randrange(1, 6)
    left = rng.randrange(n)
    upper = tuple(rng.randrange(5) for _ in range(n))
    costs = tuple(rng.randrange(-5, 10) for _ in range(n))
    forms = tuple(
      Limit(str(q), "1", tuple(rng.randrange(-3, 1 if i < left else 5) for i in range(n)), rng.randrange(-8, 17))
      for q in range(rng.randrange(1, 9))
    )
    model = Study(tuple(map(str, range(n))), upper, costs, forms)
    decisions = [x for x in product(*(range(a + 1) for a in upper)) if model.admits(x)]
    truth = {x[left:] for x in decisions}
    expanded = [(*k, i) for k, a, b in model.runs(left) for i in range(a, b + 1)]
    assert expanded == sorted(truth)
    assert model.image(left)["dispatches"] == len(truth)
    price, candidate = model.cheapest()
    assert price == min((dot(costs, row) for row in decisions), default=None)
    assert (candidate is None) == (not truth)


def test_effective_prices_and_redundancy():
  def one(high=10, unit_price=1):
    return Study(("a", "b"), (3, 2), (1, unit_price), (Limit("a", "1", (1, 1), high), Limit("b", "1", (1, 0), 1)))

  assert one(4).image() == one().image()
  assert one(2).image() != one().image()
  assert one(unit_price=2).image() != one().image()
  assert one().omit("b").image() != one().image()
  assert not one().admits([1, False]) and not one().admits([-1, 1])
  with pytest.raises(ValueError):
    list(one().runs(1))
  with pytest.raises(ValueError):
    list(one().runs(budget=1))
  with pytest.raises(ValueError):
    one(0.1)
  with pytest.raises(ValueError):
    one().omit("unknown")
