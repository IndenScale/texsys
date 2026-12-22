"""Design an adjustable matrix test program using a shared mount. Verify the exact bound independently."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from itertools import combinations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import press  # noqa:E402
from paired_input import local, source_batch, order, check, require, observation as observe, file_sha  # noqa:E402
import detent as kernel  # noqa:E402
import detent_bound as proof  # noqa:E402
from ortools.sat.python import cp_model  # noqa:E402

__all__ = ["observe"]
SCOPE = dict(
  project="indexed-layout", family="indexed_head", title="Indexed fixture and acceptance schedule", version="21.1.0"
)


def dependencies():
  return dict(
    initial=source_batch.freeze(press),
    solver=file_sha(local.HOME / "uv.lock"),
    project=file_sha(local.HOME / "pyproject.toml"),
  )


def recipe(observed):
  return dict(field="keyboard", family=SCOPE["family"], observed=observed, study=kernel.STUDY)


def paths(keys, scale, base):
  x, y, s = base
  links = defaultdict(list)
  for mode in range(1 + int(s > 0)):
    for i, j in press.links(keys, scale, (x + s * mode, y)).items():
      links[i].append((j, 2 * i + mode))
      links[j].append((i, 2 * i + mode))
  items = []
  for hub, peers in sorted(links.items()):
    for (a, k), (b, cmd) in combinations(peers, 2):
      items.append(((a, hub, b), (k, cmd)))
  return items


def optimizer(keys, scale, base):
  options = paths(keys, scale, base)
  if not options:
    return 0, []
  model = cp_model.CpModel()
  commands = [model.new_bool_var("t" + str(i)) for i in range(len(options))]
  occupancy = defaultdict(list)
  modes = defaultdict(list)
  for choose, (occupied, strokes) in zip(commands, options, strict=True):
    for node in occupied:
      occupancy[node].append(choose)
    for mode in sorted({j % 2 for j in strokes}):
      modes[mode].append(choose)
  for group in occupancy.values():
    model.add_at_most_one(group)
  used = []
  for mode, claims in sorted(modes.items()):
    active = model.new_bool_var("d" + str(mode))
    model.add_max_equality(active, claims)
    used.append(active)
  model.add(sum(commands) >= 1)
  net = sum(commands) - sum(used) + 1
  model.maximize(net)
  solver = cp_model.CpSolver()
  solver.parameters.num_workers = 1
  solver.parameters.random_seed = 0
  solver.parameters.max_deterministic_time = 1.5
  status = solver.solve(model)
  require(status == cp_model.OPTIMAL, "unproven_cp_bound")
  gain = solver.value(net)
  check(gain == solver.best_objective_bound, "No matching primal and dual costs")
  triples = [pair for var, (_, pair) in zip(commands, options, strict=True) if solver.value(var)]
  return gain, triples


def ordered(triples):
  return sorted((code for group in triples for code in group), key=lambda k: (k % 2, k // 2))


def truncate(keys, triples):
  # Retain both modes when both were used. The threshold always allows at least two triples in this case.
  modes = {c % 2 for pair in triples for c in pair}
  count = (len(keys) + 9) // 10 + len(modes) - 1
  take = {next(i for i, pair in enumerate(triples) if any(c % 2 == k for c in pair)) for k in modes}
  for j in range(len(triples)):
    if len(take) == count:
      break
    take.add(j)
  check(len(take) == count, "unrealizable throughput threshold")
  return ordered([triples[j] for j in sorted(take)])


def solve(rule):
  kernel.validate(rule)
  ticket = proof.certificate(rule)
  require(ticket["value"], "no_indexed_setting")
  o = rule["observed"]
  total = sum(map(len, o["variants"]))
  variants = o["variants"]
  base = ticket["mount"]
  plan = list(base)
  slower = list(base)
  changes = 0
  for i, (keys, target) in enumerate(zip(variants, ticket["savings"], strict=True)):
    gain, triples = optimizer(keys, o["ticks_per_u"], base)
    check(gain == target and gain > 0, "CP-SAT and packing proof disagree")
    plan.append(ordered(triples))
    changes += int(len({k % 2 for k in plan[-1]}) == 2)
    slower.append(truncate(keys, triples))
    if i == 0:
      skip = triples[0][1]
  value = proof.prove(rule, ticket)
  check(value == proof.calculate(rule, dict(plan=plan)), "Reference does not attain the certificate")
  worst = proof.calculate(rule, dict(plan=slower))
  check(worst == sum(9 * len(keys) // 10 for keys in variants), "Missing threshold witness")
  require(value < worst, "no_efficiency_range")
  # Removing one of two adjacent strokes leaves a detectable open but an undetectable transposition.
  alias = deepcopy(plan)
  alias[3].remove(skip)
  duplicate = deepcopy(plan)
  duplicate[3].append(plan[3][0])
  reversed_rows = [group[::-1] for group in plan[3:]]
  choices = dict(
    reference=dict(plan=plan),
    permutation=dict(plan=plan[:3] + reversed_rows),
    alternative=dict(plan=slower),
    initial=dict(plan=[8, 0, 0, *([] for _ in variants)]),
    alias=dict(plan=alias),
    repeated=dict(plan=duplicate),
    missing={},
    absent=None,
    invalid=[],
    claim=dict(plan=plan, quality=1),
    omission=dict(plan=plan[:-1]),
    boolean=dict(plan=[True, *plan[1:]]),
    fraction=dict(plan=[float(plan[0]), *plan[1:]]),
    overtravel=dict(plan=[23, 8, 2, *plan[3:]]),
    locked=dict(plan=[plan[0], plan[1], 0, [1], *plan[4:]]),
    unindexed=dict(plan=[plan[0], plan[1], 1, *plan[3:]]),
  )
  return (
    dict(
      value=value,
      worst=worst,
      variants=len(variants),
      single=total,
      indexed_variants=changes,
      paired=sum(map(len, plan[3:])),
      grid=ticket["grid"],
      candidates=ticket["candidates"],
    ),
    ticket,
    choices,
  )


def equivalence(rule, metrics, ticket):
  return press.equivalence(rule, metrics, ticket)


def judge(profile, certificate, design):
  return press.dispatch.grade(profile, certificate, design, kernel, proof)


def packet(code, r, lineage, ticket, answers):
  return order(code, r, lineage, ticket, answers, kernel, proof, judge, "index")


def prompt(record):
  return """Design a common test head and a press program per keyboard configuration.
Each key is [row,column,center_x,center_y,width,height]. Dimensions are in
ticks, with ticks_per_u ticks per key pitch. Use exact centers. Each stroke
produces an unordered set of closed addresses. Release between strokes.
Assume ideal alignment and readout. Ignore travel and debounce times.

Return plan [dx,dy,step,list_0,...,list_last] using only integers and lists.
The mount and step are shared across the entire lot. In eighths of a pitch,
dy is 0, 8 or 16, step is 0, 2, 4, 6 or 8, and -24 <= dx <= dx+step <= 24.
For dy=0 require dx>=8. Each list gives distinct simultaneous commands in
order. Encode command 2*i+k for key index i (zero-based) and mode k=0 or 1.
Mode 1 needs positive step. The second tip must hit another key at displacement
(dx+k*step,dy)*ticks_per_u/8 from i. Require two different rows and two
different columns. Reusing a key with another command is allowed.

After the pairs, the controller singly presses every untouched key once.
Each key needs a unique nonempty set of stroke numbers, so every single open
switch and every single swap of addresses can be identified. Each stroke costs
one cycle. Each change between consecutive pair modes also costs one cycle.
Initial mode, retraction for singles and resets between configurations are free.
Use at most floor(0.9 * key count) cycles per configuration, including singles
and mode changes. Minimize the total cycles over one run of every configuration."""
