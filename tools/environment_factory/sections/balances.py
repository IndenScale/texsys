"""Conservation for counted, rated inventories with separately declared scope and aggregate meaning."""

from __future__ import annotations
from collections import Counter
from dataclasses import dataclass, asdict
from texsys.environments.contracts import require


def positive(n):
  require(type(n) is int and n > 0, "invalid_discrete_amount")
  return n


@dataclass(frozen=True)
class Claim:
  # Integer kW. Explicit approximation expands by half the last stated decimal unit.
  dimension: str
  kind: str
  kw: int
  quantum: int = 0

  def check(self, dimension, total):
    require(self.dimension == dimension and type(self.quantum) is int and self.quantum >= 0, "incompatible_amount")
    positive(self.kw)
    if self.kind == "sum":
      require(2 * abs(total - self.kw) <= self.quantum, "aggregate_disagrees")
    else:
      require(
        self.kind == "service_ceiling" and dimension == "electrical_output" and self.quantum == 0, "unknown_aggregate"
      )
      require(self.kw <= total, "unreachable_declared_service")


def close(rows, counts, claims):
  """rows are (scope, dimension, amount, kW, optional exact product).
  No duty is inferred by multiplying a service limit or dividing an aggregate.
  """
  require(rows and counts and claims, "uncorroborated_inventory")
  first, dimension = rows[0][:2]
  require(first and dimension in {"thermal_input", "electrical_output"}, "unknown_unit_domain")
  bins = Counter()
  for scope, unit, n, kw, product in rows:
    require(scope == first and unit == dimension, "mixed_inventory_scope")
    bins[positive(kw)] += positive(n)
    require(product is None or positive(product) == n * kw, "subtotal_disagrees")
  quantity = sum(bins.values())
  total = sum(k * v for k, v in bins.items())
  require(all(positive(c) == quantity for c in counts), "inventory_disagrees")
  for claim in claims:
    claim.check(dimension, total)
  return dict(boundary=dimension, tiers=[[bins[k], k] for k in sorted(bins)]), dict(
    units=quantity, kw=total, counts=counts, claims=[asdict(c) for c in claims]
  )
