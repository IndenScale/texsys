"""Independent certificates for identifying tests. Exact path and three-site packing bounds."""

from __future__ import annotations
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations
from texsys.evidence import canonical_json_digest as fingerprint
from texsys.environments.contracts import require

SETTINGS = tuple(
  (x, y, s) for y in (0, 8, 16) for x in range(-24 if y else 8, 25) for s in range(0, 9, 2) if x + s <= 24
)
INDEX = frozenset(SETTINGS)
VECTORS = frozenset((x, y) for x, y, s in SETTINGS if s == 0)


def calculate(rule, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  plan = candidate["plan"]
  o = rule["observed"]
  if type(plan) is not list or len(plan) != len(o["variants"]) + 3 or any(type(n) is not int for n in plan[:3]):
    return None
  if tuple(plan[:3]) not in INDEX:
    return None
  dx, dy, s = plan[:3]
  scale = o["ticks_per_u"]
  price = 0
  for keys, row in zip(o["variants"], plan[3:], strict=True):
    if (
      type(row) is not list
      or not all(type(i) is int and 0 <= i < 2 * len(keys) for i in row)
      or len(set(row)) != len(row)
    ):
      return None
    pairs = []
    for code in row:
      i = code // 2
      if code % 2 and not s:
        return None
      r, c, x, y, *_ = keys[i]
      matches = [
        j
        for j, (a, b, u, v, _, _) in enumerate(keys)
        if a != r and b != c and 8 * (v - y) == dy * scale and 8 * (u - x) == (dx + s * (code % 2)) * scale
      ]
      if len(matches) != 1:
        return None
      pairs.append((i, matches[0]))
    counts = Counter(node for pair in pairs for node in pair)
    if any(counts[i] == counts[j] == 1 for i, j in pairs):
      return None
    switches = sum((i ^ j) & 1 for i, j in zip(row, row[1:], strict=False))
    cost = len(row) + len(keys) - len(counts) + switches
    if 10 * cost > 9 * len(keys):
      return None
    price += cost
  return price


def graph(keys, scale):
  bank = defaultdict(list)
  for i, (r, c, x, y, *_) in enumerate(keys):
    for j in range(i + 1, len(keys)):
      a, b, u, v, *_ = keys[j]
      if r == a or c == b:
        continue
      dx, rx = divmod(8 * (u - x), scale)
      dy, ry = divmod(8 * (v - y), scale)
      if rx or ry:
        continue
      if (dx, dy) in VECTORS:
        bank[dx, dy].append((i, j))
      elif (-dx, -dy) in VECTORS:
        bank[-dx, -dy].append((j, i))
  return {k: tuple(edges) for k, edges in bank.items()}


@lru_cache(maxsize=24000)
def components(edges):
  # A component with v vertices saves at most one cycle and contains a connected triple.
  parents = {}

  def root(i):
    while i != parents[i]:
      i = parents[i]
    return i

  for i, j in edges:
    parents.setdefault(i, i)
    parents.setdefault(j, j)
    parents[root(i)] = root(j)
  return sum(n // 3 for n in Counter(root(i) for i in parents).values())


@lru_cache(maxsize=24000)
def relaxation(a, b):
  first = components(a)
  second = components(b)
  mono = max(first, second)
  if not a or not b:
    return mono, mono
  return mono, max(mono, components(a + b) - 1)


@lru_cache(maxsize=12000)
def pack(edges):
  # Eliminate a vertex either alone or together with a triple containing it.
  # Split whenever the remaining hypergraph disconnects. No pruning on witness quality.
  near = defaultdict(list)
  for i, j in edges:
    near[i].append(j)
    near[j].append(i)
  sites = defaultdict(set)
  for j, peers in near.items():
    for i, k in combinations(peers, 2):
      triple = (1 << i) | (1 << j) | (1 << k)
      for m in (i, j, k):
        sites[1 << m].add(triple)
  ranked = {k: tuple(sorted(v)) for k, v in sites.items()}
  states = 0

  @lru_cache(maxsize=16000)
  def best(mask):
    nonlocal states
    states += 1
    require(states <= 32000, "packing_bound_budget")
    parts = {}
    active = mask
    while active:
      bit = active & -active
      active ^= bit
      candidates = [t for t in ranked[bit] if t & mask == t]
      if candidates:
        parts[bit] = candidates
      else:
        mask ^= bit
    if not parts:
      return 0
    pivot = min(parts, key=lambda b: len(parts[b]))
    cluster = todo = pivot
    while todo and cluster != mask:
      pick = todo & -todo
      todo ^= pick
      for group in parts[pick]:
        todo |= group & ~cluster
        cluster |= group
    if cluster != mask:
      return best(cluster) + best(mask ^ cluster)
    cap = mask.bit_count() // 3
    score = 0
    for triple in parts[pivot]:
      score = max(score, 1 + best(mask ^ triple))
      if score == cap:
        return cap
    if (mask.bit_count() - 1) // 3 > score:
      score = max(score, best(mask ^ pivot))
    return score

  result = best(sum(sites))
  best.cache_clear()
  return result


def pair(bank, setting):
  x, y, s = setting
  return bank.get((x, y), ()), bank.get((x + s, y), ()) if s else ()


@lru_cache(maxsize=32)
def minimum(layouts, scale):
  tables = [graph(keys, scale) for keys in layouts]
  n = [len(keys) for keys in layouts]
  need = [(v + 9) // 10 for v in n]
  candidates = []
  for setting in SETTINGS:
    bounds = []
    for bank, lo in zip(tables, need, strict=True):
      baseline, ceiling = relaxation(*pair(bank, setting))
      if ceiling < lo:
        break
      bounds.append((baseline, ceiling))
    else:
      candidates.append((-sum(v for _, v in bounds), sum(a != b for a, b in bounds), setting, bounds))
  most = 0
  winner = None
  target = ()
  for limit, _, setting, bounds in sorted(candidates):
    if -limit <= most:
      break
    savings = []
    for bank, (one, both), lo in zip(tables, bounds, need, strict=True):
      amount = one
      if both > one:
        a, b = pair(bank, setting)
        amount = max(one, pack(a + b) - 1)
      if amount < lo:
        break
      savings.append(amount)
    else:
      if sum(savings) > most:
        most = sum(savings)
        winner = setting
        target = tuple(savings)
  return (sum(n) - most if winner else 0), winner, target, len(candidates)


def certificate(rule):
  o = rule["observed"]
  cost, choice, savings, candidates = minimum(tuple(tuple(map(tuple, k)) for k in o["variants"]), o["ticks_per_u"])
  return dict(
    value=cost, mount=list(choice) if choice else None, savings=list(savings), candidates=candidates, grid=len(SETTINGS)
  )


def prove(rule, proof):
  facts = certificate(rule)
  if not facts["value"] or fingerprint(proof) != fingerprint(facts):
    raise ValueError("Uncertified lower bound")
  return facts["value"]
