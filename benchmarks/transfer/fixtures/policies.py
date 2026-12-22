"""Pre-registered, data-independent and nominal-geometry controls. Only the development split selects constant indices."""

from __future__ import annotations
from collections import Counter
from itertools import combinations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/fixtures"))
import fixture_lab as lab  # noqa: E402
from fixture_paths import fingerprint  # noqa: E402
from tripod_proof import effort, enumerate_valid  # noqa: E402
from texsys.strict_json import load  # noqa: E402


def jobs(root):
  for task in sorted((root / "harbor/primary/tasks").iterdir()):
    yield task.name, load(task / "tests/contract.json")["recipe"]


def fit(root):
  table = Counter()
  keys = {}
  for name, r in jobs(root):
    valid = enumerate_valid(r)
    table.update(valid.keys())
    keys[name] = fingerprint(sorted(valid))
  chosen = min(table, key=lambda k: (-table[k], k))
  return dict(inputs=keys, triple=list(chosen), passes=table[chosen], examples=len(keys))


def volume(r):
  sites = r["observed"]["sites"]

  def area(t):
    (x, y, _), (a, b, _), (c, d, _) = (sites[i] for i in t)
    return abs((x - c) * (b - d) - (y - d) * (a - c))

  return max(combinations(range(len(sites)), 3), key=area)


def baseline(r, frozen):
  scored = {ids: k for ids in lab.statics.cases(r) if (k := effort(r, ids, nominal=True)) is not None}
  lab.check(scored, "An eligible design should satisfy nominal conditions")
  return {
    name: dict(plan=[list(ids)])
    for name, ids in {
      "constant": frozen["triple"],
      "widest": volume(r),
      "nominal": min(scored, key=lambda k: (scored[k], k)),
    }.items()
  }
