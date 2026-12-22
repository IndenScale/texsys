"""An independent, post-freeze quality study. Only feasible witnesses may tighten a design upper bound.

No candidate is used in a prompt. The verifier, the assignment and the score remain frozen.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import itertools
import math
from pathlib import Path
import sys
from time import perf_counter

import networkx as nx
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools/environment_factory"))
from intake import configure, encode, file_sha, write  # noqa: E402

configure()
from texsys.environments.verify import evaluate  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from adjudicate import judge  # noqa: E402
from observations import reconcile  # noqa: E402


def star_packing(g):
  """Pack disjoint length-two paths. Each will be the root of a component."""
  n = len(g)
  bound = 0
  for nodes in nx.connected_components(g):
    sub = g.subgraph(nodes)
    lim = len(sub) // 3
    if nx.is_bipartite(sub):
      a, b = nx.bipartite.sets(sub)
      lim = min(lim, len(a), len(b))
    bound += lim
  if not bound:
    raise ValueError("no separation possible")
  # A complete bipartite graph attains its bound by direct construction.
  if nx.is_connected(g) and nx.is_bipartite(g):
    a, b = nx.bipartite.sets(g)
    if g.number_of_edges() == len(a) * len(b):
      left, right = sorted(a), sorted(b)
      pairs = list(zip(left[:bound], right[:bound], strict=True))
      forest = list(pairs)
      for i, x in enumerate(left[bound:] + right[bound:]):
        u, v = pairs[i % bound]
        forest.append((x, v if x in a else u))
      return forest, n - bound, "bipartite_construction"
  # A binary centre variable consumes two arcs and cannot itself be a leaf.
  edges = sorted(g.to_directed().edges)
  width = n + len(edges)
  matrix = lil_matrix((2 * n + 1, width), dtype=np.int32)
  for i in range(n):
    matrix[i, i] = -2
    matrix[n + i, i] = 1
    matrix[-1, i] = 1
  for i, (a, b) in enumerate(edges, n):
    matrix[a, i] = 1
    matrix[n + b, i] = 1
  result = milp(
    c=[-1] * n + [0] * len(edges),
    integrality=1,
    bounds=Bounds(0, 1),
    constraints=LinearConstraint(matrix.tocsr(), [0] * (2 * n + 1), [0] * n + [1] * n + [bound]),
    options={"time_limit": 1.5, "node_limit": 10000, "mip_rel_gap": 0.0},
  )
  if result.x is None:
    return [], n - bound, "component_bound"
  forest = [edge for x, edge in zip(result.x[n:], edges, strict=True) if x > 0.5]
  known = set(itertools.chain.from_iterable(forest))
  if len(known) * 2 != 3 * len(forest):
    raise ValueError("invalid packed paths")
  # Every attached vertex keeps the number of components unchanged.
  while len(known) < n:
    edge = next(((u, v) for u, v in edges if u in known and v not in known), None)
    if edge is None:
      return [], n - bound, "uncovered_component"
    forest.append(edge)
    known.add(edge[1])
  limit = bound
  if result.success:
    limit = min(bound, round(-result.fun))
  status = "component_bound" if limit == bound else "integer_program"
  return forest, n - limit, status


def probes(o):
  ix = {}
  for pos, (u, v) in enumerate(o["probes"]):
    ix.setdefault(tuple(sorted((u, v))), pos)
  graph = nx.Graph()
  graph.add_nodes_from(range(len(o["endpoints"])))
  graph.add_edges_from(ix)
  forest, lower, method = star_packing(graph)
  return sorted(ix[tuple(sorted(pair))] for pair in forest) or None, lower, method


def network(f, o):
  """Exact unbounded knapsack relaxation. A witness that uses few enough types closes the gap."""
  n = f["nodes"]
  width = f["packages_per_node"] * o["links_per_package"]
  ports = o["ports"]
  best = {}
  for leaves in range(width, ports + 1):
    for spines in range(o["spine_out"] + 1, ports):
      room = min(ports - spines, spines - o["spine_out"])
      hi = min(n, leaves * room // width)
      overhead = o["unit_switch"] * (leaves + spines) + o["unit_cable"] * leaves * spines
      for size in range((leaves + width - 1) // width, hi + 1):
        option = (overhead, leaves, spines)
        if size not in best or best[size] > option:
          best[size] = option
  lens = np.asarray(sorted(best))
  costs = np.asarray([best[i][0] for i in lens])
  values = np.zeros(n + 1, dtype=np.int64)
  choice = np.zeros(n + 1, dtype=np.int64)
  for qty in range(1, n + 1):
    m = min(qty, len(lens))
    options = costs[:m] + values[qty - lens[:m]]
    j = int(np.argmin(options))
    values[qty] = options[j]
    choice[qty] = lens[j]
  count = Counter()
  rest = n
  while rest:
    size = int(choice[rest])
    if not 0 < size <= rest:
      raise ValueError("bad path")
    count[size] += 1
    rest -= size
  schedule = [[copies, size, *best[size][1:]] for size, copies in sorted(count.items(), reverse=True)]
  return (
    (schedule if len(count) <= o["max_pod_types"] else None),
    int(values[n]) + n * width * o["unit_cable"],
    "pod_partition",
  )


def racks(f, lower):
  """One lost train forces a k-bin partition. A common reserve realizes any such partition."""
  bins = f["active"]
  rows = f["distribution"]
  dims = list(itertools.product(range(len(rows)), range(bins)))
  amounts = [x["count"] for x in rows]
  eq = [[int(i == j) for i, b in dims] + [0] for j in range(len(rows))]
  lim = [[rows[i]["kw"] * int(b == c) for i, b in dims] + [-1] for c in range(bins)]
  result = milp(
    c=[0] * len(dims) + [1],
    integrality=1,
    bounds=Bounds([0] * len(dims) + [lower], [amounts[i] for i, b in dims] + [f["ups_kw"]]),
    constraints=[LinearConstraint(eq, amounts, amounts), LinearConstraint(lim, -np.inf, 0)],
    options={"time_limit": 4, "node_limit": 20000, "mip_rel_gap": 0.0},
  )
  if result.x is None:
    return None, lower, "loss_average"
  plan = [[b, bins] for x, (_, b) in zip(result.x[:-1], dims, strict=True) for _ in range(round(x))]
  return plan, round(result.fun) if result.success else lower, "common_reserve"


def modules(f, o):
  """Fix the largest installed module as lost and solve a bounded minimum-cost covering problem."""
  total = 0
  plan = []
  for medium in ["liquid", "air"]:
    options = sorted(zip(o[medium + "_kw"], o[medium + "_cost"], range(3), strict=True))
    demand = math.ceil(f["it_kw"] * f[medium + "_pct"] / 100)

    @lru_cache(maxsize=None)
    def cover(residual, bays, top, options=tuple(options)):
      if residual <= 0:
        return 0, ()
      if bays == 0 or residual > top * bays:
        return math.inf, ()
      return min(
        (cost + val, (index, *indices))
        for size, cost, index in options
        if size <= top
        for val, indices in [cover(residual - size, bays - 1, size)]
      )

    value, slots = min(
      (cost + val, (index, *indices))
      for size, cost, index in options
      for val, indices in [cover(demand, o["max_units_per_bank"] - 1, size)]
    )
    total += value
    plan.append([slots.count(i) for i in range(3)])
  return plan, total, "lost_largest_cover"


def improve(recipe, score):
  f, o = recipe["observed"], recipe["study"]
  kind = recipe["family"]
  if kind == "diagnose":
    return probes(o)
  if kind == "fabric":
    return network(f, o)
  if kind == "thermal":
    return modules(f, o)
  if kind == "transfer" and score["lower_bound"] != score["value"]:
    return racks(f, score["lower_bound"])
  if kind == "fixture":
    lower = max(max(Counter(t).values()) for t in zip(*f["sites"], strict=True))
    return None, lower, "terminal_degree"
  if kind == "transfer":
    return None, score["lower_bound"], "loss_average"
  raise ValueError("unknown family")


def check(contract, candidate):
  result = evaluate(contract, encode(candidate))
  value = judge(contract["recipe"], candidate)
  if value is None or result["status"] != "pass" or result["quality"]["value"] != value:
    raise ValueError("infeasible witness")
  reconcile(contract["recipe"], candidate, result)
  return result


def audit(folder, out):
  contract = load(folder / "contract.json")
  previous = load(folder / "reference.json")
  alternative = load(folder / "alternative.json")
  reference = check(contract, previous)
  other = check(contract, alternative)
  before = reference["quality"]
  recipe = contract["recipe"]
  start = perf_counter()
  plan, lower, method = improve(recipe, before)
  elapsed = round(perf_counter() - start, 6)
  best, proof = previous, reference
  if plan:
    design = dict(plan=plan)
    score = check(contract, design)
    if score["quality"]["value"] < before["value"]:
      best, proof = design, score
  value = proof["quality"]["value"]
  lower = max(lower, before["lower_bound"])
  if lower > min(value, other["quality"]["value"]):
    raise ValueError("lower bound contradicted " + str(folder))
  if other["quality"]["value"] < value:
    best, proof = alternative, other
    value = proof["quality"]["value"]
  if best != previous:
    write(out / "better" / folder.parent.name / folder.name / "design.json", best)
  return dict(
    contract=contract["digest"],
    family=recipe["family"],
    method=method,
    metric=before["metric"],
    prior_bound=before["lower_bound"],
    lower=lower,
    reference=before["value"],
    alternative=other["quality"]["value"],
    best=value,
    gap=value - lower,
    unique_objectives=len({value, before["value"], other["quality"]["value"]}),
    candidate=proof["candidate"],
    seconds=elapsed,
  )


def run(roots, out):
  tasks = {}
  out.mkdir(parents=True, exist_ok=False)
  inputs = []
  for root in roots:
    source = load(root / "report.json")
    inputs.append(source["semantic_digest"])
    for code, row in source["subjects"].items():
      if row["stage"] != "verified":
        continue
      for assignment in row["tasks"]:
        key = code + "/" + assignment
        folder = root / key
        if key in tasks:
          if load(folder / "contract.json")["digest"] != tasks[key]["contract"]:
            raise ValueError("conflicting duplicate: " + key)
          continue
        tasks[key] = audit(folder, out)
  counts = defaultdict(Counter)
  for record in tasks.values():
    c = counts[record["family"]]
    c["tasks"] += 1
    c["bound_met"] += int(not record["gap"])
    c["reference_improved"] += int(record["reference"] > record["best"])
    c["distinct_costs"] += int(record["unique_objectives"] > 1)
    c["tighter_bound"] += int(record["lower"] > record["prior_bound"])
  write(
    out / "report.json",
    dict(
      format="texsys.transfer.quality/1", inputs=inputs, tool=file_sha(Path(__file__)), counts=dict(counts), tasks=tasks
    ),
  )
  for name, count in counts.items():
    print(name, dict(count))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("output", type=Path)
  p.add_argument("roots", type=Path, nargs="+")
  a = p.parse_args()
  run(a.roots, a.output)
