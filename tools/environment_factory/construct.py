"""Witness generation only. The isolated judge never imports the design solver."""

from __future__ import annotations

from itertools import product
import math

import networkx as nx
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp


def fixture(f, o):
  """Pad a bipartite graph to a regular multigraph, then peel perfect matchings."""
  n = max(f["rows"], f["columns"])
  left, right = range(n), range(n, 2 * n)
  graph = nx.MultiGraph()
  graph.add_nodes_from(left, bipartite=0)
  graph.add_nodes_from(right, bipartite=1)
  for i, (r, c) in enumerate(f["sites"]):
    graph.add_edge(r, n + c, site=i)
  width = max(v for _, v in graph.degree)
  a = [i for i in left for _ in range(width - graph.degree[i])]
  b = [i for i in right for _ in range(width - graph.degree[i])]
  for r, c in zip(a, b, strict=True):
    graph.add_edge(r, c, site=None)
  plan = [None] * len(f["sites"])
  for frame in range(width):
    matching = nx.algorithms.bipartite.hopcroft_karp_matching(graph, top_nodes=set(left))
    for i in left:
      j = matching[i]
      key = next(iter(graph[i][j]))
      site = graph[i][j][key]["site"]
      if site is not None:
        plan[site] = frame
      graph.remove_edge(i, j, key=key)
  return plan


def fabric(f, o):
  """Find a low-cost repeated pod with at most one residual pod. No claim of global optimality."""
  total = f["nodes"]
  lanes = f["packages_per_node"] * o["links_per_package"]

  def options(count):
    for leaves in range(lanes, min(o["ports"], count * lanes) + 1):
      fan = math.ceil(count * lanes / leaves)
      spines = fan + o["spine_out"]
      if fan + spines <= o["ports"]:
        cost = (leaves + spines) * o["unit_switch"] + (count * lanes + leaves * spines) * o["unit_cable"]
        yield (cost, leaves, spines)

  pods = {}
  for width in range(1, min(total, o["ports"] ** 2 // (2 * lanes)) + 1):
    best = min(options(width), default=None)
    if best:
      pods[width] = best
  designs = []
  for width, (unit, leaves, s) in pods.items():
    n, rest = divmod(total, width)
    lines = [[n, width, leaves, s]]
    cost = n * unit
    if rest:
      if rest not in pods:
        continue
      extra, lr, sr = pods[rest]
      lines.append([1, rest, lr, sr])
      cost += extra
    designs.append((cost, lines))
  return min(designs)[1]


def transfer(f, o, *, balance=True):
  """Integer rack counts by class and directed pair. Construct using capacity, not equality to a drawing."""
  rails = list(range(f["active"] + f["reserve"]))
  rows = f["distribution"]
  dims = [(i, a, b) for i, a, b in product(range(len(rows)), rails, rails) if a != b]
  eq = []
  counts = []
  for i, r in enumerate(rows):
    eq.append([int(j == i) for j, a, b in dims])
    counts.append(r["count"])
  limits = []
  for case in [None, *rails]:
    for t in rails:
      limits.append([r["kw"] * int((b if a == case else a) == t) for i, a, b in dims for r in [rows[i]]])
  if balance:
    # Peak kW is an epigraph variable. Exclude physically impossible totals before search.
    grain = math.gcd(*(row["kw"] for row in rows))
    minimum = grain * math.ceil(f["it_kw"] / (f["active"] * grain))
    if minimum > f["ups_kw"]:
      raise ValueError("insufficient_surviving_kw")
    coeffs = [0] * len(dims) + [1]
    bounds = Bounds([0] * len(dims) + [minimum], [np.inf] * len(dims) + [f["ups_kw"]])
    equal = LinearConstraint([line + [0] for line in eq], counts, counts)
    caps = LinearConstraint([line + [-1] for line in limits], -np.inf, 0)
  else:
    coeffs = [a + 1 + (b + 1) / 10 + (idx * 17 % 31) / 100 for idx, (_, a, b) in enumerate(dims)]
    bounds = Bounds(0, np.inf)
    equal = LinearConstraint(eq, counts, counts)
    caps = LinearConstraint(limits, 0, f["ups_kw"])
  result = milp(
    c=np.asarray(coeffs),
    integrality=1,
    bounds=bounds,
    constraints=[equal, caps],
    options={"node_limit": 20000, "time_limit": 12, "mip_rel_gap": 0.001},
  )
  if result.x is None:
    raise ValueError("integer_allocation_unresolved")
  return [[a, b] for (_, a, b), count in zip(dims, result.x[: len(dims)], strict=True) for _ in range(round(count))]


def thermal(f, o):
  banks = []
  for key in ("liquid", "air"):
    demand = f["it_kw"] * f[key + "_pct"] * 10
    options = []
    for a, b, c in product(range(o["max_units_per_bank"] + 1), repeat=3):
      if not 2 <= a + b + c <= o["max_units_per_bank"]:
        continue
      qty = [a, b, c]
      values = [size for i, size in enumerate(o[key + "_kw"]) for _ in range(qty[i])]
      if (sum(values) - max(values)) * 1000 < demand:
        continue
      price = sum(x * y for x, y in zip(o[key + "_cost"], qty, strict=True))
      options.append((price, qty))
    if not options:
      from texsys.environments.contracts import Outside

      raise Outside("no_admissible_module_bank")
    banks.append(min(options)[1])
  return banks


def diagnose(f, o):
  """Reverse deletion of redundant probes. Coverage and a separating witness must survive every deletion."""
  from texsys.environments.contracts import Outside

  edges = o["probes"]
  # Parallel edges have the same measurement. Start with one representative of each.
  unique = {}
  for idx, edge in enumerate(edges):
    unique.setdefault(tuple(sorted(edge)), idx)
  graph = nx.Graph()
  graph.add_nodes_from(range(len(o["endpoints"])))
  graph.add_edges_from(unique)

  # Only endpoints of an erased edge can be left without an observation or in an isolated pair.
  def ambiguous(u):
    return not graph.degree(u) or (graph.degree(u) == 1 and graph.degree(next(iter(graph[u]))) == 1)

  results = []
  for order in (sorted(unique), sorted(unique, reverse=True)):
    graph.add_edges_from(unique)
    for a, b in order:
      graph.remove_edge(a, b)
      if ambiguous(a) or ambiguous(b):
        graph.add_edge(a, b)
    results.append(sorted(unique[tuple(sorted(pair))] for pair in graph.edges))
  smallest = min(results, key=lambda plan: (len(plan), plan))
  if len(smallest) >= len(edges):
    raise Outside("no_probe_selection_tradeoff")
  return smallest


SOLVERS = {"fixture": fixture, "fabric": fabric, "transfer": transfer, "thermal": thermal, "diagnose": diagnose}


def solve(recipe):
  name = recipe["family"]
  f, o = recipe["observed"], recipe["study"]
  return dict(plan=SOLVERS[name](f, o))


def variant(recipe):
  """An independently usable alternate with measurably different objectives where possible."""
  family = recipe["family"]
  f, o = recipe["observed"], recipe["study"]
  if family == "fixture":
    plan = fixture(f, o)
    at = next(i for i, value in enumerate(plan) if plan.count(value) > 1)
    plan[at] = max(plan) + 1
  elif family == "diagnose":
    plan = list(range(len(o["probes"])))
  elif family == "fabric":
    leaves = f["packages_per_node"]
    plan = [[f["nodes"], 1, leaves, 2]]
  elif family == "transfer":
    count = f["active"] + f["reserve"]
    plan = [[(a + 1) % count, (b + 1) % count] for a, b in transfer(f, o, balance=False)]
  else:
    plan = thermal(f, o)
    if sum(plan[0]) < o["max_units_per_bank"]:
      plan[0][0] += 1
    elif sum(plan[1]) < o["max_units_per_bank"]:
      plan[1][0] += 1
    else:
      from texsys.environments.contracts import Outside

      raise Outside("no_larger_module_control")
  return dict(plan=plan)
