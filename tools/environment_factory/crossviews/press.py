"""Design a single re-indexable twin-head keyboard tester. Use a rigid vector throughout a lot."""

from __future__ import annotations
from pathlib import Path
import sys
from copy import deepcopy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import paired_input as source  # noqa:E402
from paired_input import check, require, fingerprint, file_sha, observation as observe  # noqa:E402
import dispatch  # noqa:E402
import twin as kernel  # noqa:E402
import twin_bound as proof  # noqa:E402

__all__ = ["observe"]
SCOPE = dict(
  project="paired-layout", family="twin_head", title="Paired mechanical and matrix acceptance", version="21.0.0"
)


def dependencies():
  return dict(readers=source.readers.release(), common=file_sha(Path(dispatch.__file__)))


def recipe(observed):
  return dict(field="keyboard", family=SCOPE["family"], observed=observed, study=kernel.STUDY)


def links(keys, scale, offset):
  spot = {(x, y): k for k, (_, _, x, y, _, _) in enumerate(keys)}
  dx, dy = [i * (scale // 8) for i in offset]
  mapping = {}
  for k, (r, c, x, y, _, _) in enumerate(keys):
    j = spot.get((x + dx, y + dy))
    if j is not None and r != keys[j][0] and c != keys[j][1]:
      mapping[k] = j
  return mapping


def triples(keys, scale, offset):
  mapping = links(keys, scale, offset)
  starts = []
  for first in sorted(mapping.keys() - set(mapping.values())):
    i = first
    while i in mapping and mapping[i] in mapping:
      starts.extend((i, mapping[i]))
      i = mapping[mapping[i]]
      if i not in mapping:
        break
      i = mapping[i]
  return starts


def design(o, vector):
  groups = []
  score = 0
  for keys in o["variants"]:
    starts = triples(keys, o["ticks_per_u"], vector)
    cost = len(keys) - len(starts) // 2
    if 10 * cost > 9 * len(keys):
      return None
    groups.append(starts)
    score += cost
  return score, [*vector, *groups]


def solve(rule):
  kernel.validate(rule)
  o = rule["observed"]
  ticket = proof.certificate(rule)
  schemes = []
  for dx in range(-24, 25):
    for dy in (0, 8, 16):
      if kernel.valid_vector(dx, dy):
        best = design(o, (dx, dy))
        if best:
          schemes.append(best)
  check(bool(schemes) == bool(ticket["value"]), "Discrepancy in attainability")
  require(schemes, "no_common_rigid_setting")
  cost, plan = min(schemes)
  check(
    cost == proof.prove(rule, ticket) and sum(a == cost for a, _ in schemes) == ticket["optimal_offsets"],
    "Independent bound disagrees",
  )
  low = deepcopy(plan)
  for keys, ids in zip(o["variants"], low[2:], strict=True):
    del ids[2 * ((len(keys) + 9) // 10) :]
  alt = proof.calculate(rule, dict(plan=low))
  check(alt == sum(9 * len(k) // 10 for k in o["variants"]), "Unknown least efficient plan")
  require(alt > cost, "no_efficiency_range")
  unprotected = deepcopy(plan)
  del unprotected[2][1]
  # Removes one stroke from a triple. A leftover simultaneous pair hides a transposition.
  initial = [8, 0, *([] for _ in o["variants"])]
  # The initial all-single plan must not reveal the optimal equipment vector.
  choices = dict(
    reference=dict(plan=plan),
    alternative=dict(plan=low),
    permutation=dict(plan=plan[:2] + [ids[::-1] for ids in plan[2:]]),
    initial=dict(plan=initial),
    absent=None,
    missing={},
    invalid=[],
    boolean=dict(plan=[True, *plan[1:]]),
    fraction=dict(plan=[float(plan[0]), *plan[1:]]),
    omission=dict(plan=plan[:-1]),
    overtravel=dict(plan=[25, *plan[1:]]),
    claim=dict(plan=plan, quality=1),
    alias=dict(plan=unprotected),
  )
  duplicate = deepcopy(plan)
  duplicate[2].append(plan[2][0])
  choices["repeated"] = dict(plan=duplicate)
  metrics = dict(
    value=cost,
    worst=alt,
    admitted_offsets=len(schemes),
    optimal_offsets=ticket["optimal_offsets"],
    variants=len(o["variants"]),
    single=sum(map(len, o["variants"])),
  )
  return metrics, ticket, choices


def equivalence(rule, metrics, ticket):
  # Include ordered address indices and eligible edges. Renumbering rows or columns alone has no physical effect.
  o = rule["observed"]
  fiber = []
  for keys in o["variants"]:
    viable = [(v, sorted(links(keys, o["ticks_per_u"], v).items())) for v in proof.VECTORS]
    fiber.append((len(keys), [(v, edges) for v, edges in viable if edges]))
  return fingerprint(fiber)


def judge(profile, certificate, design):
  return dispatch.grade(profile, certificate, design, kernel, proof)


def packet(code, r, lineage, ticket, answers):
  return source.order(code, r, lineage, ticket, answers, kernel, proof, judge, "twin")


def prompt(record):
  return """Design a common rigid two-tip test head and a pressing plan for each keyboard
configuration. Each configuration is tested once, in the given order. A key is
[row,column,center_x,center_y,width,height]. Dimensions use ticks_per_u ticks
per nominal key pitch. Only the given center can be pressed. The keyboard
returns an unordered set of closed matrix coordinates after each stroke, and
is released between strokes. No misalignment, travel time, or debounce model.

Return plan [dx,dy,starts_0,...,starts_last]. All entries and indices are
integers. dx is -24 through 24 in eighths of a pitch; dy is 0, 8, or 16 in
eighths. For dy=0 use dx>=8. Keep the same mounting vector for every variant.
Each starts list contains distinct zero-based key indices for the first tip,
one per simultaneous stroke. The second tip must hit the exact center displaced
by (dx,dy)*ticks_per_u/8. The two keys must have different rows and different
columns. A key may be touched by different strokes. After simultaneous strokes
the controller singly presses each untouched key once using a retractable tip.

Identify every single open switch and every single exchange of two addresses.
Thus all keys need distinct nonempty sets of stroke numbers. Every variant
must use at most floor(0.9 * its key count) strokes, including singles.
Minimize the combined stroke count across the variants."""
