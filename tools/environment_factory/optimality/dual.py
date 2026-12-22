"""Checkable lower bounds for the frozen hard tasks. Standard-library arithmetic only."""

from __future__ import annotations
from collections import Counter
from fractions import Fraction
from functools import lru_cache
from itertools import combinations, product
from math import gcd


def require(value, problem):
  if not value:
    raise ValueError(problem)


def terminals(facts):
  incidence = [Counter(k) for k in zip(*facts["sites"], strict=True)]
  largest = max(count for axis in incidence for count in axis.values())
  return dict(
    method="terminal_degree",
    value=largest,
    terminals=[[idx, i] for idx, x in enumerate(incidence) for i, n in sorted(x.items()) if n == largest],
  )


EXACT_SIZE = 14


def disjoint_triples(vertices, adj):
  """Largest family of vertex-disjoint length-two paths for a bounded component."""
  ix = {v: 1 << j for j, v in enumerate(sorted(vertices))}
  triples = set()
  for center in vertices:
    for a, b in combinations(adj[center], 2):
      triples.add(ix[center] | ix[a] | ix[b])
  incident = {bit: sorted(mask for mask in triples if mask & bit) for bit in ix.values()}

  @lru_cache(maxsize=None)
  def best(free):
    limit = free.bit_count() // 3
    if not limit:
      return 0
    first = free & -free
    maximum = 0
    for mask in incident[first]:
      if mask & free == mask:
        maximum = max(maximum, 1 + best(free ^ mask))
        if maximum == limit:
          return maximum
    return max(maximum, best(free ^ first))

  return best((1 << len(ix)) - 1)


def components(study):
  """Every feasible connected component needs three or more vertices and an edge."""
  n = len(study["endpoints"])
  adj = [set() for _ in range(n)]
  for a, b in study["probes"]:
    require(a != b and 0 <= a < n and 0 <= b < n, "Invalid probe incident pair")
    adj[a].add(b)
    adj[b].add(a)
  require(all(adj), "Isolated endpoint")
  seen = set()
  groups = []
  for i in range(n):
    if i in seen:
      continue
    color = {i: 0}
    todo = [i]
    bipartite = True
    while todo:
      u = todo.pop()
      for v in sorted(adj[u]):
        if v not in color:
          color[v] = 1 - color[u]
          todo.append(v)
        elif color[v] == color[u]:
          bipartite = False
    seen.update(color)
    potential = len(color) // 3
    allowances = None
    if bipartite:
      # If a component uses just one endpoint of this colour, that endpoint
      # must have at least two different neighbours. Count leaves at half weight.
      counts = [sum(1 + (len(adj[v]) >= 2) for v, c in color.items() if c == bit) for bit in (0, 1)]
      allowances = sorted(counts)
      potential = min(potential, min(counts) // 2)
    packed = disjoint_triples(color, adj) if len(color) <= EXACT_SIZE else None
    if packed is not None:
      require(packed <= potential, "Contradictory graph bounds")
      potential = packed
    require(potential > 0, "Unsplittable endpoint pair")
    groups.append(
      dict(
        vertices=len(color),
        partition=sorted(Counter(color.values()).values()) if bipartite else None,
        half_units=allowances,
        packing=packed,
        max_components=potential,
      )
    )
  return dict(method="components", value=n - sum(v["max_components"] for v in groups), pieces=groups)


@lru_cache(maxsize=256)
def partition(total, width, ports, outage, equipment, wire):
  """Drop the distinct-type limit. Minimize switches and cables in each pod, then partition node count."""
  require(0 < total <= 100000 and 0 < width <= ports <= 64 and 1 <= outage < ports, "Unknown pod regime")
  max_nodes = min(total, ports * ((ports - outage) // 2) // width)
  unit = []
  for n in range(1, max_nodes + 1):
    links = n * width
    options = []
    for leaves in range(width, min(ports, links) + 1):
      maximum = (links + leaves - 1) // leaves
      spines = outage + maximum
      if maximum + spines <= ports:
        options.append((leaves + spines) * equipment + (links + leaves * spines) * wire)
    require(options, "No valid pod of this size")
    unit.append(min(options))
  require(unit, "No pod allowed")
  # For more than max_nodes nodes, the recurrence always has exactly the
  # same set of shifts. One matching full window certifies periodic growth.
  period = min(range(1, len(unit) + 1), key=lambda k: (Fraction(unit[k - 1], k), k))
  price = unit[period - 1]
  costs = [0]
  stable = 0
  for size in range(1, total + 1):
    limit = min(size, max_nodes)
    best = min(unit[i] + costs[size - i - 1] for i in range(limit))
    costs.append(best)
    stable = stable + 1 if size >= period and costs[size - period] + price == best else 0
    if stable >= max_nodes and size < total:
      copies = (total - size + period - 1) // period
      return costs[total - copies * period] + copies * price, len(unit), size, period
  return costs[total], len(unit), total, 0


def pods(f, o):
  value, types, states, period = partition(
    f["nodes"],
    f["packages_per_node"] * o["links_per_package"],
    o["ports"],
    o["spine_out"],
    o["unit_switch"],
    o["unit_cable"],
  )
  return dict(method="pod_relaxation", value=value, maximum_size=types, evaluated_totals=states, period=period)


def loss(f):
  """Every loss has to fit the same indivisible loads in the surviving trains."""
  items = sorted((v["kw"] for v in f["distribution"] for _ in range(v["count"])), reverse=True)
  active = f["active"]
  total = sum(items)
  quantum = gcd(*items)
  require(total == f["it_kw"] and 1 <= total <= 1_000_000 and f["reserve"] == 1, "Loss model changed")
  average = quantum * ((total + active * quantum - 1) // (active * quantum))
  rank = max((i // active + 1) * kw for i, kw in enumerate(items))
  bound = max(average, rank)
  # Some train must achieve at least bound in any feasible state. Its load is a subset sum.
  bits = 1
  for kw in items:
    bits |= bits << kw
  possible = bits >> bound
  require(possible, "Impossible load sum")
  value = bound + (possible & -possible).bit_length() - 1
  return dict(method="lost_train", value=value, quantized_average=average, heavy_racks=rank)


@lru_cache(maxsize=256)
def bank(demand, ratings, costs, slots):
  require(len(ratings) == len(costs) == 3 and 1 <= slots <= 32, "Unsupported plant bank")
  minimum = None
  eligible = 0
  for x, y in product(range(slots + 1), repeat=2):
    for z in range(slots + 1 - x - y):
      amounts = (x, y, z)
      capacity = sum(k * n for k, n in zip(ratings, amounts, strict=True))
      maximum = max((k for k, n in zip(ratings, amounts, strict=True) if n), default=0)
      if (capacity - maximum) * 100 < demand:
        continue
      eligible += 1
      price = sum(k * n for k, n in zip(costs, amounts, strict=True))
      if minimum is None or price < minimum:
        minimum = price
  require(minimum is not None, "No feasible bank")
  return minimum, eligible


def cooling(f, o):
  require(o["losses_per_bank"] == 1, "Unexpected outage")
  bounds = {}
  for label in ("liquid", "air"):
    cost, n = bank(
      f["it_kw"] * f[label + "_pct"], tuple(o[label + "_kw"]), tuple(o[label + "_cost"]), o["max_units_per_bank"]
    )
    bounds[label] = dict(value=cost, options=n)
  return dict(method="plant_enumeration", value=sum(v["value"] for v in bounds.values()), banks=bounds)


def calculate(recipe):
  kind = recipe["family"]
  f, o = recipe["observed"], recipe["study"]
  if kind == "fixture":
    return terminals(f)
  if kind == "diagnose":
    return components(o)
  if kind == "fabric":
    return pods(f, o)
  if kind == "transfer":
    return loss(f)
  if kind == "thermal":
    return cooling(f, o)
  raise ValueError("No certified quality criterion")
