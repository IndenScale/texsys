"""Exact decision equivalence and auditable minimum portfolios on certified finite design spaces."""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from itertools import pairwise
from texsys.evidence import canonical_json_digest as pin


def require(valid, message):
  if not valid:
    raise ValueError(message)


def bits(mask):
  while mask:
    bit = mask & -mask
    yield bit.bit_length() - 1
    mask -= bit


def ordinal(costs):
  levels = {v: i for i, v in enumerate(sorted({k for k in costs if k is not None}))}
  return [levels[c] if c is not None else None for c in costs]


@lru_cache(maxsize=8)
def action_universe(domain, plans):
  require(plans and len(plans) == len(set(plans)), "Duplicate or empty domain")
  return pin([domain, plans])


@dataclass(frozen=True)
class Problem:
  label: str
  catalogue: tuple
  accepted: int
  best: int
  identity: str

  @classmethod
  def create(cls, label, domain, catalogue, mask):
    require(type(mask) is int and 0 < mask < 1 << len(catalogue), "Invalid or empty feasible set")
    require(all(type(c) is int and c > 0 for c, _ in catalogue), "Invalid price")
    # Roles of the coordinates are fixed by domain. Reorder columns before comparing different releases.
    indexed = sorted((a, c, (mask >> i) & 1) for i, (c, a) in enumerate(catalogue))
    space = action_universe(domain, tuple(r[0] for r in indexed))
    prices = [c if ok else None for _, c, ok in indexed]
    code = pin([space, ordinal(prices)])
    return cls(label, catalogue, mask, min(c for c in prices if c is not None), code)

  def verify(self, admitted, proof):
    records = sorted((self.catalogue[i][0], *self.catalogue[i][1]) for i in bits(self.accepted))
    require(records == list(admitted), "Bit order differs from the verifier")
    require(
      proof["value"] == self.best
      and proof["feasible"] == len(records)
      and proof["optimal"] == sum(x[0] == self.best for x in records),
      "Inconsistent optimum",
    )

  def minimum(self, condition):
    return min(
      ((c, a) for i in bits(self.accepted) for c, a in [self.catalogue[i]] if condition(a)), default=(None, None)
    )


def mask_from_hex(words, size):
  require(type(size) is int and size > 0 and len(words) == (size + 63) // 64, "Mask width mismatch")
  require(
    all(isinstance(w, str) and len(w) == 16 and all(c in "0123456789abcdef" for c in w) for w in words),
    "Invalid mask encoding",
  )
  mask = int("".join(reversed(words)), 16)
  require(mask.bit_length() <= size, "Nonzero padding")
  return mask


def coverage(group, threshold):
  require(group and type(threshold) is int and 0 <= threshold <= 100, "Invalid coverage threshold")
  require(len({g.identity for g in group}) == len(group), "Use each decision once")
  common = group[0].catalogue
  require(all(g.catalogue == common for g in group), "Mixed price tables or column orders")
  covers = [0] * len(common)
  for j, g in enumerate(group):
    for i in bits(g.accepted):
      if 100 * g.best >= threshold * common[i][0]:
        covers[i] |= 1 << j
  return covers


def strongest(group, targets):
  """Rank on threshold hits first. Secondary key is total efficiency, with zero for unqualified designs."""
  catalog = group[0].catalogue
  n = max(m.bit_count() for m in targets)

  def info(i):
    price = catalog[i][0]
    values = [g.best for g in group if (g.accepted >> i) & 1]
    return price, values

  choices = [i for i, t in enumerate(targets) if t.bit_count() == n]

  def rank(i):
    price, vals = info(i)
    return -Fraction(sum(vals), price), price, catalog[i][1]

  idx = min(choices, key=rank)
  price, values = info(idx)
  return dict(
    plan=catalog[idx][1],
    hits=n,
    passed=len(values),
    optimal=values.count(price),
    efficiency=round(sum(values) / (price * len(values)), 9),
    target_ties=len(choices),
  )


def maximal(targets):
  """Omit zero, duplicate and strictly dominated columns, with deterministic tie-breaking."""
  keep = {}
  for i in sorted(range(len(targets)), key=lambda j: -targets[j].bit_count()):
    t = targets[i]
    if t and all(t & ~u for u in keep):
      keep[t] = i
  return keep


def optimizer(covers, classes, packing):
  from ortools.sat.python import cp_model

  model = cp_model.CpModel()
  flags = [model.new_bool_var(str(i)) for i in range(classes if packing else len(covers))]
  if packing:
    for c in covers:
      model.add_at_most_one(flags[i] for i in bits(c))
    model.maximize(sum(flags))
  else:
    for i in range(classes):
      model.add_bool_or(x for x, c in zip(flags, covers, strict=True) if (c >> i) & 1)
    model.minimize(sum(flags))
  solver = cp_model.CpSolver()
  solver.parameters.num_search_workers = 1
  solver.parameters.random_seed = 0
  solver.parameters.max_deterministic_time = 12
  status = solver.solve(model)
  require(status in (cp_model.OPTIMAL, cp_model.FEASIBLE), "Unresolved coverage search")
  return [i for i, x in enumerate(flags) if solver.value(x)], status == cp_model.OPTIMAL


def verify_witnesses(covers, classes, witness, packing):
  require(
    witness and packing and len(set(witness)) == len(witness) and len(set(packing)) == len(packing),
    "Missing or repeated witnesses",
  )
  require(all(type(i) is int and 0 <= i < classes for i in packing), "Unknown decision")
  require(all(type(i) is int and 0 <= i < len(covers) for i in witness), "Unknown plan")
  union = 0
  for i in witness:
    union |= covers[i]
  require(union == (1 << classes) - 1, "Incomplete cover")
  mark = sum(1 << j for j in packing)
  require(all((t & mark).bit_count() <= 1 for t in covers), "One answer covers multiple lower-bound witnesses")
  require(len(witness) >= len(packing), "Contradictory portfolio")


def portfolio(group, threshold):
  covers = coverage(group, threshold)
  reduced = maximal(covers)
  masks = list(reduced)
  selected, exact = optimizer(masks, len(group), False)
  indices = [reduced[masks[i]] for i in selected]
  packing, dual_exact = optimizer(masks, len(group), True)
  verify_witnesses(covers, len(group), indices, packing)
  return dict(
    threshold=threshold,
    count=len(group),
    largest=strongest(group, covers),
    upper=len(indices),
    lower=len(packing),
    exact_by_witness=len(indices) == len(packing),
    solver_optimal=exact,
    packing_optimal=dual_exact,
    plans=[group[0].catalogue[i][1] for i in indices],
    incompatible=[group[i].label for i in packing],
  )


def curve(group, thresholds=(0, 90, 95, 98, 100)):
  if not group:
    return []
  result = [portfolio(group, t) for t in thresholds]
  for a, b in pairwise(result):
    require(
      a["threshold"] < b["threshold"] and a["largest"]["hits"] >= b["largest"]["hits"] and a["lower"] <= b["upper"],
      "Nonmonotone template certificate",
    )
  return result
