"""Solve and measure bounded fixtures. Compare integer decisions with a separate linear-system solve."""

from __future__ import annotations

from copy import deepcopy
from itertools import product, combinations
from math import comb
import igraph as ig
import numpy as np

from fixture_paths import require, encode, fingerprint
import qualified
import delivery
import tripod
import tripod_proof as reference

INSTRUCTION = """Design a three-point temporary support for a rigid, horizontally held inspection coupon.
{scale}
Choose three distinct zero-based indices from observed.sites. Each entry is
[x, y, clearance] in micrometres. The origin is the centre of the projected envelope.
A pad may touch only its given web. The conservative circular clearance from any
edge must contain a pad of study.radius_um, the extra study.edge_um allowance,
and the full radial contribution of the centre offset.
Each pad centre independently moves by up to study.offset_um on EACH axis.
Even under all those shifts the centre separation of every pair must reach
study.base_spacing_um and the three actual points must not become collinear.
A downward force study.load_n newtons has a resultant anywhere in the centred
axis-aligned rectangle with half widths ceil(span_um[i]/study.zone_divisors[i]).
Only vertical reactions at the actual three points are possible. At every position
balance force and both moments. Require each reaction to be between study.min_n
and study.max_n inclusive, for every simultaneous load and placement error.
Orientation and force inequalities after clearing the signed determinant are
multi-affine. Checking all box corners with a consistent nonzero determinant is exact.
Among feasible choices minimize the ceiling of the worst reaction fraction
(maximum reaction divided by total force, multiplied by study.parts).
Return plan as one array containing one triple of site indices, in any order.
The study concerns rigid static balance and bounded geometry. It gives no
assurance about contact stress, flexure, friction or the complete product."""


def prompt(record):
  msg = (
    "The drawing declares millimetres. The study uses the plan coordinates at that scale."
    if record["observed"]["units"] == "declared_mm"
    else "This is a derived design rescaled to study.pitch_um. Original drawing scale is unresolved."
  )
  return INSTRUCTION.format(scale=msg)


def check(x, why):
  if not x:
    raise ValueError(why)


def cases(r):
  return combinations(range(len(r["observed"]["sites"])), 3)


def linear_system(r):
  """Independent numeric comparison using a dense 3-by-3 equilibrium matrix, scaled to the part size."""
  rows = r["observed"]["sites"]
  o = r["study"]
  f = r["observed"]
  t = o["offset_um"]
  spans = np.array(f["span_um"], dtype=float)
  radii = np.ceil(spans / np.array(o["zone_divisors"]))
  loads = np.column_stack((np.array(list(product((-1, 1), repeat=2))) * radii / spans, np.ones(4))).T * o["load_n"]
  grid = np.array(list(product((-t, t), repeat=6))).reshape(64, 3, 2)
  ok = {}
  errors = []
  n = 0
  for triple in cases(r):
    subset = np.array([rows[k] for k in triple], dtype=float)
    C = subset[:, :2]
    poss = C + grid
    if np.any(subset[:, 2] < o["radius_um"] + o["edge_um"] + np.linalg.norm(grid[0, 0])):
      continue
    if np.min(np.linalg.norm(poss[:, [0, 0, 1]] - poss[:, [1, 2, 2]], axis=2)) < o["base_spacing_um"]:
      continue
    matrices = np.concatenate((poss / spans, np.ones((64, 3, 1))), axis=2).transpose(0, 2, 1)
    det = np.linalg.det(matrices)
    if np.min(det) <= 1e-11 and np.max(det) >= -1e-11:
      continue
    # One failed vertex is a valid witness. Check the rest only if it could be feasible.
    first = np.linalg.solve(matrices[0], loads)
    if np.min(first) < o["min_n"] - 1e-7 or np.max(first) > o["max_n"] + 1e-7:
      continue
    forces = np.linalg.solve(matrices, loads[None])
    n += len(forces) * 4
    if np.min(forces) < o["min_n"] - 1e-7 or np.max(forces) > o["max_n"] + 1e-7:
      continue
    residual = float(np.max(np.abs(matrices @ forces - loads)))
    check(residual < 1e-7, "unstable numerical equilibrium")
    ok[triple] = float(np.max(forces) * o["parts"] / o["load_n"])
    errors.append(residual)
  return ok, dict(max_residual_atto_n=round(max(errors, default=0) * 1e18), full_vertex_cases=n)


def equivalent(n, valid, key):
  # Incidence graph for the feasible triples. The scalar values are colours, not vertex numbers.
  items = sorted(valid.items())
  if key == "exact":
    values = [s for _, s in items]
  elif key == "rank":
    ranks = {v: i + 1 for i, v in enumerate(sorted(set(valid.values())))}
    values = [ranks[s] for _, s in items]
  else:
    values = [1] * len(items)
  labels = [0] * n + values
  graph = ig.Graph(n=len(labels), edges=[(k, n + i) for i, (sites, _) in enumerate(items) for k in sites])
  graph.vs["label"] = labels
  colors = {v: k for k, v in enumerate(sorted(set(labels)))}
  g = graph.permute_vertices(graph.canonical_permutation(color=[colors[t] for t in labels]))
  return fingerprint(dict(colors=g.vs["label"], edges=sorted(sorted(e) for e in g.get_edgelist())))


def admission(r):
  tripod.validate(r)
  valid = reference.enumerate_valid(r)
  numeric, report = linear_system(r)
  check(numeric.keys() == valid.keys(), "numeric_feasibility_disagreement")
  check(all(-1e-6 <= valid[t] - v < 1 + 1e-7 for t, v in numeric.items()), "numeric_objective_disagreement")
  n = len(r["observed"]["sites"])
  outcome = dict(all=comb(n, 3), valid=len(valid), costs=len(set(valid.values())), **report)
  outcome["form"] = {k: equivalent(n, valid, k) for k in ("exact", "rank", "feasibility")}
  rejected = {}
  for mode in ("center", "nominal"):
    rejected[mode] = [
      key
      for key in cases(r)
      if key not in valid and reference.effort(r, key, nominal=True, center=mode == "center") is not None
    ]
  outcome.update({k + "_additional": len(v) for k, v in rejected.items()})
  if not valid:
    return outcome, None, {}
  best = min(valid, key=lambda t: (valid[t], t))
  worst = max(valid, key=lambda t: (valid[t], t))
  outcome.update(best=valid[best], other=valid[worst])
  choices = dict(
    reference=dict(plan=[list(best)]), alternative=dict(plan=[list(worst)]), reversed=dict(plan=[list(reversed(best))])
  )
  for k, v in rejected.items():
    if v:
      choices[k + "_only"] = dict(plan=[list(v[0])])
  return outcome, reference.describe(valid), choices


def control_set(n, answers):
  perfect = answers["reference"]
  initial = dict(plan=[[0, 0, 0]])
  boolean = deepcopy(perfect)
  boolean["plan"][0][1] = True
  return dict(
    **answers,
    initial=initial,
    invalid=[],
    absent=None,
    missing={},
    boolean=boolean,
    unknown=dict(plan=[[0, 1, n]]),
    negative=dict(plan=[[0, 1, -1]]),
    claim=dict(perfect, quality=1, approved=True),
    compound=dict(plan=[[-1, 1, 1]], status="pass"),
    extra=dict(plan=[perfect["plan"][0], [0, 1, 2]]),
  )


def judge(profile, cert, proposal):
  hard = qualified.judge(profile, tripod, encode(proposal) if proposal is not None else None)
  ref = reference.calculate(profile["recipe"], proposal)
  check(hard["reward"] == int(ref is not None), "Conflicting eligibility")
  if ref is not None:
    check(ref == hard["quality"]["value"], "Conflicting maximum")
  else:
    check(hard["quality"] is None, "Score leakage")
  extra = qualified.earned(profile, hard, cert, reference)
  return hard, extra


def make(code, r, source, proof, answers):
  require(proof and proof["count"] >= 2, "no_design_freedom")
  require(answers["reference"] != answers["alternative"], "no_objective_spread")
  profile = qualified.bind(r, source, tripod)
  cert = qualified.certificate(profile, proof, reference)
  controls = {}
  verdicts = {}
  choices = control_set(len(r["observed"]["sites"]), answers)
  for tag, doc in choices.items():
    hard, extra = judge(profile, cert, doc)
    status = (
      "pass"
      if tag in ("reference", "alternative", "reversed")
      else "indeterminate"
      if tag in ("absent", "missing")
      else "error"
      if tag == "invalid"
      else "fail"
    )
    check(hard["status"] == status, "control polarity " + tag)
    controls[tag] = {key: hard[key] for key in ("candidate", "digest", "status", "metrics", "reward")}
    verdicts[tag] = extra
  check(
    verdicts["reversed"]["rewards"] == verdicts["reference"]["rewards"] == dict(reward=1, efficiency=1, at_bound=1)
    and 0 < verdicts["alternative"]["rewards"]["efficiency"] < 1,
    "quality ranking",
  )
  return dict(
    name=code.lower() + "-support",
    profile=profile,
    record=delivery.record(profile, "keyboard", code, "Fixture study " + code, choices["initial"]),
    certificate=cert,
    choices=choices,
    controls=controls,
    grades=verdicts,
  )
