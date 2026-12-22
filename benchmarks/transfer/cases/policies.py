"""Compare a frozen constant path, an incomplete optical model, a greedy design and full optimization."""

from __future__ import annotations
from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/flatstock"))
from stock import local, survey, proof, kernel, batches  # noqa: E402
from texsys.strict_json import load  # noqa: E402


def elapsed(plan, o):
  poses = [o["home_um"], *[o["stops_um"][k] for k in plan], o["home_um"]]
  return len(plan) * o["exposure_ms"] + sum(kernel.travel(x, y, o) for x, y in zip(poses[:-1], poses[1:], strict=True))


def fit(root):
  count = Counter()
  regs = {}
  for path in sorted((root / "harbor/primary/tasks").iterdir()):
    r = load(path / "tests/contract.json")["recipe"]
    batches.check(r["study"] == kernel.STUDY, "Unexpected machine")
    good = survey.combinations_count(r)
    count.update(good)
    regs[path.name] = local.fingerprint(sorted(good))
  k = min(count, key=lambda x: (-count[x], x.bit_count(), elapsed(proof.expand(x), kernel.STUDY), x))
  return dict(training=regs, choice=list(proof.expand(k)), passes=count[k], examples=len(regs))


def greedy(recipe):
  o = recipe["study"]
  options = proof.choices(recipe)
  poses = o["stops_um"]
  loc = o["home_um"]
  answer = []
  visible = [{j for j, item in enumerate(options) if i in item} for i in range(len(poses))]
  todo = set(range(len(options)))
  while todo and len(answer) < o["capacity"]:
    best = min(range(len(poses)), key=lambda n: (-len(todo & visible[n]), kernel.travel(loc, poses[n], o), n))
    if not (visible[best] & todo):
      break
    answer.append(best)
    loc = poses[best]
    todo -= visible[best]
  return dict(plan=answer)


def baseline(r, control):
  centered = deepcopy(r)
  # Use a 2 µm box with 1 µm less border per edge to represent exactly its centre under a strict positive-width API.
  centers = [[(a + c) // 2, (b + d) // 2] for a, b, c, d in r["observed"]["boxes"]]
  centered["observed"]["boxes"] = [[x - 1, y - 1, x + 1, y + 1] for x, y in centers]
  centered["study"]["border_um"] -= 1
  groups = proof.choices(centered)
  o = r["study"]
  for q, allowed in zip(centers, groups, strict=True):
    batches.check(
      allowed == tuple(i for i, p in enumerate(o["stops_um"]) if kernel.surplus(q + q, p, o) >= 0),
      "Invalid centre relaxation",
    )
  nominal = deepcopy(r)
  nominal["study"]["offset_um"] = 0
  center_plan = proof.solve(centered)[1]
  nominal_plan = proof.solve(nominal)[1]
  route = greedy(r)
  for item in (nominal_plan, center_plan, route):
    batches.check(item, "Missing baseline candidate")
  return dict(
    constant=dict(plan=control["choice"]),
    greedy=route,
    center=center_plan,
    nominal=nominal_plan,
    sorted_greedy=dict(plan=sorted(route["plan"])),
  )
