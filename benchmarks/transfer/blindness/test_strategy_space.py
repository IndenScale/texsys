"""Check the distinction between coverage, admissibility, ordinal preference and information cost."""

from itertools import product
from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from strategy_replay import actions, space  # noqa:E402
import strategy_bound as proof  # noqa:E402


def make(mask, prices=(95, 100, 100), label="d", reverse=False):
  items = tuple((c, (i,)) for i, c in enumerate(prices))
  return space.Problem.create(label, "controls", items[::-1] if reverse else items, mask)


def brute(masks, n):
  return min(s.bit_count() for s in range(1 << n) if all(s & m for m in masks))


def test_complete_ordinal_equivalence():
  source = make(3)
  assert make(3, (19, 20, 1)).identity == make(6, reverse=True).identity == source.identity
  for other in (make(7), make(3, (1, 1, 2)), make(3, (6, 4, 3))):
    assert other.identity != source.identity
  with pytest.raises(ValueError):
    space.coverage([source, make(3)], 0)
  with pytest.raises(ValueError):
    space.coverage([source, make(6, reverse=True)], 90)


def test_threshold_including_ties_and_small_gaps():
  tasks = [make(3, label="x"), make(6, label="y")]
  expected = [(2, 1), (2, 1), (2, 1), (1, 2), (1, 2)]
  for row, (hits, count) in zip(space.curve(tasks), expected, strict=True):
    assert row["largest"]["hits"] == hits and row["upper"] == count
    assert proof.certified(tasks, row["threshold"], row["plans"])["minimum"] == count
  with pytest.raises(ValueError, match="Smaller"):
    proof.certified(tasks, 95, [[0], [1]])
  with pytest.raises(ValueError, match="not covered"):
    proof.certified(tasks, 96, [[1]])
  with pytest.raises(ValueError, match="repeated"):
    proof.certified(tasks, 95, [[1], [1]])
  with pytest.raises(ValueError):
    space.verify_witnesses([1, 3, 2], 2, [0, 2], [0, 1])


def test_nonintegral_relaxation_needs_branching():
  tasks = [make(t, label=str(t)) for t in (3, 5, 6)]
  result = space.portfolio(tasks, 0)
  assert result["lower"] == 1 and result["upper"] == 2
  assert proof.certified(tasks, 0, result["plans"])["minimum"] == 2


def test_lower_bounds_against_all_subsets():
  rnd = Random(1041)
  for n in range(1, 10):
    for _ in range(24):
      clauses = [rnd.randint(1, (1 << n) - 1) for _ in range(rnd.randint(1, 16))]
      count = brute(clauses, n)
      assert proof.covers_required(clauses, count)[0]
      assert not proof.covers_required(clauses, count + 1)[0]
  with pytest.raises(TimeoutError):
    proof.covers_required([3, 5, 6], 2, limit=1)


def test_public_bounds_and_rotation():
  assert actions.contiguous([1, 1, 0, 0, 0, 1])
  assert not actions.contiguous([1, 0, 1, 0, 1, 0])
  assert sum(actions.contiguous(x) for x in product((0, 1), repeat=6)) == 32
  assert actions.shortest({"arms_mm": [14, 17, 20], "min_arm_per_stroke": 4}, 3500) == 14
  assert actions.shortest({"arms_mm": [14, 17, 20], "min_arm_per_stroke": 4}, 3501) == 17
  assert actions.shortest({"arms_mm": [14, 17, 20], "min_arm_per_stroke": 4}, 5001) is None
  for x, wanted in ((30000, 4), (30001, 5)):
    data = dict(study=dict(rating_mw=10000), observed=dict(waves=[dict(phases=[[x, []]])]))
    assert actions.peak(data)["plan"][0] == wanted


@pytest.mark.parametrize(
  ("mask", "size"),
  [([], 1), (["0000000000000002"], 1), (["0001"], 4), (["0000000000000000"], 65), (["00000000000000fg"], 64)],
)
def test_wrong_mask(mask, size):
  with pytest.raises(ValueError):
    space.mask_from_hex(mask, size)


def test_bit_index_and_strict_receipt():
  assert space.mask_from_hex(["0000000000000002", "0000000000000001"], 65) == 2 + (1 << 64)
  a = make(3)
  a.verify([(95, 0), (100, 1)], dict(value=95, feasible=2, optimal=1))
  with pytest.raises(ValueError):
    a.verify([(95, 0), (100, 2)], dict(value=95, feasible=2, optimal=1))
  with pytest.raises(ValueError):
    make(0)
  with pytest.raises(ValueError):
    make(8)
