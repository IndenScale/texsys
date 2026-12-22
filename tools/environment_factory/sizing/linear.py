"""Small integer row model. The standalone checker evaluates arithmetic, never a solver or candidate expression."""

from __future__ import annotations
from dataclasses import dataclass
from math import gcd
from texsys.environments.contracts import require, count
from texsys.environments.verify import need, nonnegative
from texsys.evidence import canonical_json_digest as fingerprint

MAX = 10**17


def reduce_terms(terms):
  pairs = [(u, v) for u, v in terms if v]
  require(pairs and len({u for u, v in pairs}) == len(pairs), "empty or duplicate terms")
  return tuple(sorted(pairs))


@dataclass(frozen=True)
class Row:
  name: str
  target: str
  case: str
  terms: tuple
  unit: str
  op: str
  bound: int
  trigger: tuple

  def value(self, x):
    return sum(a * x[i] for i, a in self.terms)

  def active(self, x):
    return not self.trigger or any(x[i] for i in self.trigger)

  def observation(self, x):
    value = self.value(x)
    margin = {"<=": self.bound - value, ">=": value - self.bound, "=": -abs(value - self.bound)}[self.op]
    return dict(
      rule=self.name,
      target=self.target,
      case=self.case,
      value=value,
      op=self.op,
      limit=self.bound,
      unit=self.unit,
      margin=margin,
      status="pass" if margin >= 0 else "fail",
    )


@dataclass(frozen=True)
class Goal:
  target: str
  terms: tuple
  denominator: int

  def value(self, x):
    total = sum(a * x[i] for i, a in self.terms)
    return (total + self.denominator - 1) // self.denominator


class Problem:
  def __init__(self, upper, objective, unit):
    self.upper = [list(row) for row in upper]
    self.maximum = [x for row in self.upper for x in row]
    require(
      1 <= len(self.upper) <= 512
      and all(0 < len(row) <= 256 for row in self.upper)
      and len(self.maximum) <= 4096
      and all(count(x, 1000000) for x in self.maximum),
      "invalid variable bounds",
    )
    self.objective = objective
    self.unit = unit
    self.rows = []
    self.goals = []

  def terms(self, pairs):
    terms = reduce_terms(pairs)
    require(
      all(nonnegative(i, len(self.maximum) - 1) and count(abs(a), MAX) for i, a in terms)
      and sum(self.maximum[i] * abs(a) for i, a in terms) <= MAX,
      "coefficient range",
    )
    return terms

  def add(self, rule, target, case, terms, op, bound, unit, when=()):
    keys = tuple(sorted(set(when)))
    require(
      op in ("<=", ">=", "=")
      and nonnegative(abs(bound), MAX)
      and all(nonnegative(i, len(self.maximum) - 1) for i in keys),
      "invalid constraint",
    )
    self.rows.append(Row(rule, target, case, self.terms(terms), unit, op, bound, keys))

  def minimize(self, target, terms, denominator=1):
    terms = self.terms(terms)
    require(count(denominator, MAX) and all(a > 0 for u, a in terms), "objective coefficients")
    k = gcd(denominator, *(a for u, a in terms))
    self.goals.append(Goal(target, tuple((i, a // k) for i, a in terms), denominator // k))

  def schema(self):
    require(0 < len(self.rows) <= 16384 and 0 < len(self.goals) <= 4096, "empty or excessive model")
    return dict(
      upper=self.upper,
      rows=[vars(r) for r in self.rows],
      metric=self.objective,
      unit=self.unit,
      goals=[vars(g) for g in self.goals],
    )

  def signature(self):
    return fingerprint(self.schema())

  def partition(self, x):
    output = []
    start = 0
    for row in self.upper:
      output.append(list(x[start : start + len(row)]))
      start += len(row)
    require(start == len(x), "wrong solution dimension")
    return output

  def flatten(self, plan):
    need(type(plan) is list and len(plan) == len(self.upper), "one list per decision group")
    result = []
    for index, (values, bounds) in enumerate(zip(plan, self.upper, strict=True)):
      need(type(values) is list and len(values) == len(bounds), f"wrong width in group {index}")
      need(all(nonnegative(v, b) for v, b in zip(values, bounds, strict=True)), f"invalid count in group {index}")
      result.extend(values)
    return result

  def check(self, plan):
    x = self.flatten(plan)
    observations = [r.observation(x) for r in self.rows if r.active(x)]
    require(observations, "missing checks")
    if any(o["status"] != "pass" for o in observations):
      return observations, None
    peak = max(term.value(x) for term in self.goals)
    return observations, dict(metric=self.objective, direction="min", unit=self.unit, value=peak)
