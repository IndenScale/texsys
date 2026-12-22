"""Certified job-index transport for simultaneous tests and capacity-constrained work windows.

A transport is a candidate transformation. It does not reuse a score, approval,
witness or contract and it is never applied during adjudication.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
from math import gcd
import json

import igraph as ig


def require(ok, issue):
  if not ok:
    raise ValueError(issue)


def natural(value, limit):
  return type(value) is int and 1 <= value <= limit


def digest(data):
  raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
  return "sha256:" + sha256(raw).hexdigest()


@dataclass(frozen=True)
class Schedule:
  unit: str
  horizon: int
  capacity: int
  loads: tuple[int, ...]
  occupied: tuple[tuple[int, ...], ...]

  def __post_init__(self):
    require(
      self.unit in ("mW", "operation", "frame") and natural(self.horizon, 1024) and natural(self.capacity, 10**12),
      "Unknown resource budget",
    )
    require(
      type(self.loads) is tuple and type(self.occupied) is tuple and 2 <= len(self.loads) == len(self.occupied) <= 512,
      "Invalid job inventory",
    )
    for value, resources in zip(self.loads, self.occupied, strict=True):
      require(
        natural(value, 10**11)
        and type(resources) is tuple
        and 1 <= len(resources) <= 32
        and all(type(i) is int and 0 <= i < 4096 for i in resources)
        and len(set(resources)) == len(resources),
        "Invalid work item",
      )

  @classmethod
  def from_rule(cls, rule):
    f, p = rule["observed"], rule["study"]
    if rule["family"] == "batch":
      require(
        set(f) == {"exclusive", "weights"}
        and set(p) == {"capacity", "unit", "windows"}
        and p["unit"] in ("operation", "mW"),
        "Unrecognized window study",
      )
      return cls(p["unit"], p["windows"], p["capacity"], tuple(f["weights"]), tuple(tuple(a) for a in f["exclusive"]))
    require(
      rule["family"] == "fixture"
      and p["exclusivity"] == ["logical-row", "logical-column"]
      and set(p) == {"exclusivity", "frame_limit"},
      "Unrecognized fixture study",
    )
    sites = f["sites"]
    require(
      natural(f["rows"], 2048)
      and natural(f["columns"], 2048)
      and all(type(i) is int and type(j) is int and 0 <= i < f["rows"] and 0 <= j < f["columns"] for i, j in sites),
      "Unaddressable contact",
    )
    return cls("frame", p["frame_limit"], len(sites), (1,) * len(sites), tuple((i, f["rows"] + j) for i, j in sites))

  @property
  def size(self):
    return len(self.loads)

  def binding(self):
    return digest([self.unit, self.horizon, self.capacity, self.loads, self.occupied])

  def conflicts(self, a, b):
    return self.loads[a] + self.loads[b] > self.capacity or not set(self.occupied[a]).isdisjoint(self.occupied[b])


@dataclass(frozen=True)
class Labelling:
  problem: str
  original: tuple[int, ...]


def identify(work):
  # The canonical order is recovered from vertex attributes rather than assuming
  # a direction convention for the graph library's permutation vector.
  resources = defaultdict(list)
  for i, used in enumerate(work.occupied):
    for r in used:
      resources[r].append(i)
  edges = {pair for members in resources.values() for pair in combinations(members, 2)}
  edges.update((i, j) for i, j in combinations(range(work.size), 2) if work.loads[i] + work.loads[j] > work.capacity)
  divisor = gcd(work.capacity, *work.loads)
  graph = ig.Graph(n=work.size, edges=sorted(edges))
  graph.vs["origin"] = list(range(work.size))
  graph.vs["cost"] = [v // divisor for v in work.loads]
  ranks = {v: i for i, v in enumerate(sorted(set(work.loads)))}
  canonical = graph.permute_vertices(graph.canonical_permutation(color=[ranks[v] for v in work.loads]))
  form = dict(
    family="batch",
    horizon=work.horizon,
    unit=work.unit,
    capacity=work.capacity // divisor,
    graph=sorted(tuple(sorted(edge)) for edge in canonical.get_edgelist()),
    cost=canonical.vs["cost"],
  )
  return Labelling(digest(form), tuple(canonical.vs["origin"]))


def certify(before, after, permutation):
  """All integer checks, independent of graph canonicalization."""
  require(
    before.unit == after.unit and before.horizon == after.horizon and before.size == after.size,
    "Different units or horizon",
  )
  require(
    type(permutation) is tuple
    and len(permutation) == before.size
    and all(type(v) is int for v in permutation)
    and sorted(permutation) == list(range(before.size)),
    "Expected a bijection",
  )
  for i, u in enumerate(permutation):
    require(before.loads[i] * after.capacity == after.loads[u] * before.capacity, "Different normalized loads")
    for j in range(i):
      require(before.conflicts(i, j) == after.conflicts(u, permutation[j]), "Incompatible concurrency")
  return digest([before.binding(), after.binding(), permutation])


@dataclass(frozen=True)
class Alignment:
  indexes: tuple[int, ...]
  proof: str

  @classmethod
  def between(cls, source, target, *, labels=None):
    left, right = labels or (identify(source), identify(target))
    require(left.problem == right.problem, "No common schedule class")
    lookup = dict(zip(left.original, right.original, strict=True))
    perm = tuple(lookup[i] for i in range(source.size))
    return cls(perm, certify(source, target, perm))

  def apply(self, before, after, decision):
    require(certify(before, after, self.indexes) == self.proof, "Stale source or target")
    require(
      type(decision) is dict
      and set(decision) == {"plan"}
      and type(decision["plan"]) is list
      and len(decision["plan"]) == before.size,
      "Invalid allocation length or declaration",
    )
    values = [None] * before.size
    for v, i in zip(decision["plan"], self.indexes, strict=True):
      require(type(v) is int and 0 <= v < before.horizon, "Invalid slot")
      values[i] = v
    return {"plan": values}

  def reverse(self, before, after):
    require(self.proof == certify(before, after, self.indexes), "Alignment is not valid")
    indexes = tuple(sorted(range(before.size), key=self.indexes.__getitem__))
    return Alignment(indexes, certify(after, before, indexes))
