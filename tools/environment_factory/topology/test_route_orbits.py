"""Test actual incidence counts on all small scopes without assuming the split formulas."""

from itertools import permutations
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import route_orbits as arcs  # noqa:E402


def histograms(n, k=6):
  if k == 1:
    yield (n,)
    return
  for i in range(n + 1):
    for rest in histograms(n - i, k - 1):
      yield (i, *rest)


def explicit(spec):
  retained = set()
  for z in histograms(spec.devices):
    pairs = [e for e, n in zip(arcs.EDGES, z, strict=True) for _ in range(n)]
    if any(sum(group in ends for ends in pairs) > spec.installed for group in range(3)):
      continue
    for down in (-1, 0, 1, 2):
      normal = down < 0
      final = [(b if down == a else a) for a, b in pairs]
      if any(
        not ((spec.low if normal else 0) <= final.count(k) <= (spec.high if normal else spec.surviving))
        for k in range(3)
      ):
        break
    else:
      retained.add(z)
  return retained


@pytest.mark.parametrize(
  "spec", [arcs.metering(i) for i in (6, 7, 8)] + [arcs.original(i) for i in (3, 4, 5, 6, 7, 8, 12)]
)
def test_all_directed_assignments(spec):
  raw = explicit(spec)
  assert raw == set(arcs.directed(spec))
  actual, orbits, support = arcs.options(spec)
  assert (
    actual == len(raw)
    and set(orbits) == {arcs.orbit(x) for x in raw}
    and set(support) == {arcs.support(x) for x in raw}
  )


def test_label_symmetry_preserves_direction():
  z = (1, 2, 3, 4, 5, 6)
  for names in permutations(range(3)):
    table = {(names[i], names[j]): n for (i, j), n in zip(arcs.EDGES, z, strict=True)}
    assert arcs.orbit(tuple(table[k] for k in arcs.EDGES)) == arcs.orbit(z)
  assert arcs.orbit((3, 5, 1, 6, 2, 4)) != arcs.orbit(z)
  assert arcs.options(arcs.metering(8)) == (3, ((1, 1, 2, 1, 2, 1),), ((1, 1, 1, 1, 1, 1),))
  assert len(arcs.options(arcs.metering(7))[2]) == 3
  assert len(arcs.options(arcs.metering(6))[2]) == 7


def test_changes_require_new_scope():
  p = arcs.metering(8)
  assert arcs.options(p)[0] > 0 and arcs.options(arcs.Ports(8, 2, 3, 8, 3))[0] == 0
  for bad in ((1, 2, 3), (-1, 0, 0, 1, 1, 1), (True, 0, 0, 0, 0, 0)):
    with pytest.raises(ValueError):
      arcs.orbit(bad)
  for n in (5, 9, True):
    with pytest.raises(ValueError):
      arcs.metering(n)
