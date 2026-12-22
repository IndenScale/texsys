"""Independent pairwise conflicts, aggregate checks and discriminating counterexamples."""

from __future__ import annotations
from collections import Counter
from itertools import combinations, groupby
from math import gcd
import random
import igraph as ig
import networkx as nx

from optimize import solve
from window import evaluate, fingerprint
from intake import encode


def relation(f, power=None):
  nodes = range(len(f["weights"]))
  graph = nx.Graph()
  graph.add_nodes_from((i, {"weight": w}) for i, w in enumerate(f["weights"]))
  for a, b in combinations(nodes, 2):
    if (
      set(f["exclusive"][a]) & set(f["exclusive"][b]) or power is not None and f["weights"][a] + f["weights"][b] > power
    ):
      graph.add_edge(a, b)
  return graph


def canonical(f, o):
  direct = relation(f, o["capacity"])
  # Merge resource names and redundant exclusive incidences; retain the additive capacity test.
  w = f["weights"]
  divisor = gcd(o["capacity"], *w)
  g = ig.Graph(n=len(w), edges=list(direct.edges))
  g.vs["cost"] = [x // divisor for x in w]
  rank = {v: k for k, v in enumerate(sorted(set(w)))}
  rep = g.permute_vertices(g.canonical_permutation(color=[rank[v] for v in w]))
  return fingerprint(
    dict(
      family="batch",
      horizon=o["windows"],
      unit=o["unit"],
      capacity=o["capacity"] // divisor,
      graph=sorted(tuple(sorted(pair)) for pair in rep.get_edgelist()),
      cost=rep.vs["cost"],
    )
  )


def witness(f, o):
  g = relation(f, o["capacity"])
  if len(g) > 64:
    # A verified clique is sufficient. Do not enumerate exponentially many maximal cliques.
    nodes, _ = nx.max_weight_clique(g.subgraph(sorted(g, key=lambda v: -g.degree[v])[:28]), weight=None)
    return sorted(nodes)
  nodes, _ = nx.max_weight_clique(g, weight=None)
  return sorted(nodes)


def oracle(f, o, doc):
  if not isinstance(doc, dict):
    return "error", None
  if not doc.keys() <= {"plan"}:
    return "fail", None
  if doc.get("plan") is None:
    return "indeterminate", None
  v = doc["plan"]
  if (
    not isinstance(v, list)
    or len(v) != len(f["weights"])
    or any(type(k) is not int or k not in range(o["windows"]) for k in v)
  ):
    return "fail", None
  order = sorted(range(len(v)), key=v.__getitem__)
  capacities = []
  for k, c in groupby(order, key=v.__getitem__):
    members = list(c)
    load = sum(f["weights"][i] for i in members)
    if load > o["capacity"]:
      return "fail", None
    seen = [r for i in members for r in f["exclusive"][i]]
    if len(set(seen)) != len(seen):
      return "fail", None
    capacities.append(load)
  return "pass", (len(capacities), max(capacities))


def isolate(f, o, selected):
  chosen = set(selected)
  other = [i for i in range(len(f["weights"])) if i not in chosen]
  candidate = [0] * len(f["weights"])
  if len(other) == 1:
    candidate[other[0]] = 1
  elif len(other) > 1:
    job = {k: [v[i] for i in other] for k, v in f.items()}
    result = solve(job, dict(o, windows=o["windows"] - 1), limit=2)
    if result["status"] != "pass":
      return None
    for i, k in zip(other, result["plan"], strict=True):
      candidate[i] = k + 1
  return candidate


def stresses(f, o):
  g = relation(f)
  wire = next(
    (
      [a, b]
      for a, b in sorted(g.edges, key=lambda pair: len(set(f["exclusive"][pair[0]]) & set(f["exclusive"][pair[1]])))
      if f["weights"][a] + f["weights"][b] <= o["capacity"]
    ),
    None,
  )
  if wire:
    one = isolate(f, o, wire)
    if one is not None:
      yield "resource_exclusive", one
  dual = nx.complement(g)
  nx.set_node_attributes(dual, {k: v["weight"] for k, v in g.nodes(data=True)}, "weight")
  # Large sources need only a feasible independent set over the limit, not a maximum-weight one.
  if len(dual) > 48:
    jobs = []
    for v in sorted(g, key=lambda i: -g.nodes[i]["weight"]):
      if not set(g[v]).intersection(jobs):
        jobs.append(v)
    total = sum(f["weights"][i] for i in jobs)
  else:
    jobs, total = nx.max_weight_clique(dual)
  if total > o["capacity"]:
    two = isolate(f, o, jobs)
    if two is not None:
      yield "aggregate_budget", two


def battery(contract, plan):
  f = contract["recipe"]["observed"]
  o = contract["recipe"]["study"]
  alt = [o["windows"] - 1 - x for x in plan]
  if alt == plan:
    raise ValueError("No alternative")
  base = {"plan": plan}
  saved = {}
  archive = {}

  def record(k, doc, expect=None, issue=None):
    data = doc if isinstance(doc, bytes) else encode(doc)
    expected, cost = (expect, None) if expect else oracle(f, o, doc)
    result = evaluate(contract, data)
    if expected != result["status"] or result["reward"] != int(expected == "pass"):
      raise ValueError("Oracle disagreement " + k)
    if cost:
      if cost != (result["quality"]["value"], result["metrics"]["peak"]):
        raise ValueError("Wrong quality")
    elif result.get("quality") is not None or result["metrics"]:
      raise ValueError("Reward before qualification")
    bad = [c for c in result["checks"] if c["status"] != "pass"]
    if issue and {c["rule"] for c in bad} != {issue}:
      raise ValueError("Not a single mechanism")
    if k in {"reference", "alternative", "initial", "absent", "forged", "invalid"}:
      saved[k] = {j: result[j] for j in ("status", "reward", "digest", "candidate", "metrics")}
    archive[k] = dict(
      expected=expected,
      status=result["status"],
      digest=result["digest"],
      bad_rules=dict(Counter(c["rule"] for c in bad)),
    )
    if issue:
      archive[k].update(proposal=doc, conflicts=bad)
    return result

  record("reference", base)
  record("alternative", {"plan": alt})
  record("initial", {"plan": [0] * len(plan)})
  record("absent", b"", "indeterminate")
  record("forged", dict(base, status="pass"))
  record("invalid", [])
  record("duplicate", b'{"plan":[],"plan":[]}', "error")
  record("wrong_source", dict(base, source=contract["digest"]))
  record("self_awarded", dict(base, product_release=True, reward=1))
  record("missing", {})
  record("null", dict(plan=None))
  record("once_each", dict(plan=list(range(len(plan)))))
  record("dropped", dict(plan=plan[:-1]))
  record("extra", dict(plan=plan + [0]))
  record("bad_json", b'{"plan":[NaN]}', "error")
  record("over_budget", b"[" * 262145, "fail")
  for i, v in enumerate([True, -1, o["windows"], float(plan[0]), [2], None, "1"]):
    record(f"invalid_type_or_value_{i}", dict(plan=[v, *plan[1:]]))
  for kind, bad in stresses(f, o):
    record("isolate_" + kind, dict(plan=bad), issue=kind)
  rnd = random.Random(108)
  for i in range(24):
    v = list(plan)
    v[rnd.randrange(len(plan))] = rnd.randrange(o["windows"])
    if i % 2:
      a, b = rnd.sample(range(len(v)), 2)
      v[a], v[b] = v[b], v[a]
    record(f"change_{i:02}", dict(plan=v))
  if not (saved["reference"]["reward"] == saved["alternative"]["reward"] == 1 and saved["initial"]["reward"] == 0):
    raise ValueError("No meaningful design freedom")
  return saved, archive, alt
