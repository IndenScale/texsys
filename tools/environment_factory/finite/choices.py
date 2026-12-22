"""Nonnegative bounded integer studies. CP-SAT and a separate exhaustive interval scan."""

from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
import json

from ortools.sat.python import cp_model


def ensure(test, message):
  if not test:
    raise ValueError(message)


def dot(a, b):
  return sum(x * y for x, y in zip(a, b, strict=True))


def encode(row):
  return json.dumps(row, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"


@dataclass(frozen=True, slots=True)
class Limit:
  code: str
  unit: str
  weights: tuple[int, ...]
  high: int

  def slack(self, values):
    return self.high - dot(self.weights, values)


@dataclass(frozen=True, slots=True)
class Study:
  labels: tuple[str, ...]
  upper: tuple[int, ...]
  tariff: tuple[int, ...]
  limits: tuple[Limit, ...]

  def __post_init__(self):
    n = len(self.labels)
    ensure(
      1 <= n <= 256 and len(set(self.labels)) == n and all(type(k) is str and k for k in self.labels),
      "Ambiguous columns",
    )
    ensure(len(self.upper) == n and all(type(v) is int and 0 <= v <= 10**7 for v in self.upper), "Bad domain")
    ensure(0 < len(self.limits) <= 4096 and len({t.code for t in self.limits}) == len(self.limits), "Ambiguous rows")
    ensure(
      all(type(t.code) is str and t.code and type(t.unit) is str and t.unit for t in self.limits), "Missing quantity"
    )
    for a, b in [(self.tariff, 0)] + [(row.weights, row.high) for row in self.limits]:
      ensure(len(a) == n and type(b) is int and all(type(v) is int for v in a), "Not integral")
      ensure(abs(b) + dot(tuple(map(abs, a)), self.upper) < 2**51, "Unsafe integer expression")

  def admits(self, values):
    return (
      type(values) in {tuple, list}
      and len(values) == len(self.upper)
      and all(type(v) is int and 0 <= v <= u for v, u in zip(values, self.upper, strict=True))
      and all(t.slack(values) >= 0 for t in self.limits)
    )

  def omit(self, *groups):
    left = tuple(t for t in self.limits if t.code.split("/", 1)[0] not in groups)
    ensure(set(groups) <= {t.code.split("/", 1)[0] for t in self.limits}, "Absent relaxation")
    return Study(self.labels, self.upper, self.tariff, left)

  def cheapest(self, *, effort=2.0):
    model = cp_model.CpModel()
    values = [model.new_int_var(0, n, k) for k, n in zip(self.labels, self.upper, strict=True)]
    for row in self.limits:
      model.add(dot(row.weights, values) <= row.high).with_name(row.code)
    cost = dot(self.tariff, values)
    model.minimize(cost)
    engine = cp_model.CpSolver()
    engine.parameters.num_workers = 1
    engine.parameters.random_seed = 0
    engine.parameters.max_deterministic_time = effort
    status = engine.solve(model)
    if status == cp_model.INFEASIBLE:
      return None, None
    ensure(status == cp_model.OPTIMAL, "No exact CP-SAT result")
    decision = [int(engine.value(v)) for v in values]
    value = dot(self.tariff, decision)
    # CP-SAT also emits two scaled binary64 summaries. Even with integral
    # prices those can shift a few ulps when presolve divides the objective.
    terms = model.proto.objective
    ensure(
      terms.offset == 0
      and terms.scaling_factor in (0, 1)
      and model.has_objective()
      and self.admits(decision)
      and value == int(engine.value(cost)) == engine.response_proto.inner_objective_lower_bound,
      "Inexact integer witness",
    )
    return value, decision

  def runs(self, capacity=0, *, budget=4_000_000):
    """Every distinct dispatch with at least one installation. Final coordinate as an inclusive interval."""
    ensure(type(capacity) is int and 0 <= capacity < len(self.labels), "No split")
    ensure(all(max(c.weights[:capacity], default=0) <= 0 for c in self.limits), "Non-monotone installation")
    high = self.upper[capacity:]
    constraints = []
    for row in self.limits:
      tail = row.weights[capacity:]
      limit = row.high - dot(row.weights[:capacity], self.upper[:capacity])
      lower = dot(tuple(min(0, x) for x in tail), high)
      if lower > limit:
        return
      if dot(tuple(max(0, x) for x in tail), high) <= limit:
        continue
      constraints.append((tail, limit - lower))
    # Nonnegative residuals at entry. Each decision uses a*x minus
    # min(0, a*upper), so the rest of the box can only cost more.
    layers = [[(j, w[i], min(0, w[i] * u)) for j, (w, _) in enumerate(constraints) if w[i]] for i, u in enumerate(high)]
    residual = [z for _, z in constraints]

    def visit(prefix):
      nonlocal budget
      budget -= 1
      ensure(budget >= 0, "Unresolved search budget")
      i = len(prefix)
      lo = 0
      hi = high[i]
      for j, a, shift in layers[i]:
        rhs = residual[j] + shift
        if a > 0:
          hi = min(hi, rhs // a)
        else:
          lo = max(lo, -((-rhs) // a))
      if hi < lo:
        return
      if i + 1 == len(high):
        yield prefix, lo, hi
        return
      for x in range(lo, hi + 1):
        for j, a, shift in layers[i]:
          residual[j] -= a * x - shift
        yield from visit((*prefix, x))
        for j, a, shift in layers[i]:
          residual[j] += a * x - shift

    yield from visit(())

  def image(self, capacity=0):
    """A collision-resistant sufficient condition for equality of feasible designs and their exact scores.

    Rows for installation, the domain, and all prices on feasible dispatches are kept.
    A different installation description may still implement the same decision relation.
    """
    digest = sha256()
    provisions = sorted((c.weights, c.high) for c in self.limits if any(c.weights[:capacity]))
    digest.update(encode((self.upper, provisions, self.tariff[:capacity])))
    entries = count = 0
    for prefix, lo, hi in self.runs(capacity):
      base = dot(self.tariff[capacity:-1], prefix)
      prices = (base + self.tariff[-1] * lo, base + self.tariff[-1] * hi)
      digest.update(encode((prefix, lo, hi, prices)))
      entries += 1
      count += hi - lo + 1
    return dict(form="sha256:" + digest.hexdigest(), dispatches=count, intervals=entries)
