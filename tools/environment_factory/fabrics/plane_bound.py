"""Exact certificate by pairing minimal single-plane reservations. Does not import the public assessor."""

from functools import lru_cache
from texsys.evidence import canonical_json_digest as pin


def calculate(rule, candidate):
  if type(candidate) is not dict or candidate.keys() != {"plan"}:
    return None
  classes = rule["observed"]["classes"]
  v = candidate["plan"]
  if type(v) is not list or len(v) != 2 * len(classes) or any(type(x) is not int or not 0 <= x <= 24 for x in v):
    return None
  sheets = [[], []]
  for (links, available), a, b in zip(classes, v[::2], v[1::2], strict=True):
    if a + b > available:
      return None
    sheets[0].extend([links] * a)
    sheets[1].extend([links] * b)
  total = 0
  for sheet in sheets:
    if not sheet or sum(map(len, sheet)) > 24:
      return None
    blocks = sorted(map(sum, sheet))
    if sum(blocks) < 200 or sum(blocks[:-1]) < 100:
      return None
    total += sum(100 + rate for siblings in sheet for rate in siblings)
  return total


def key(facts):
  # Stock exceeding the two end caps cannot affect this design.
  return tuple((len(links), sum(links), min(n, 2 * (24 // len(links)))) for links, n in facts["classes"])


def frontier(items):
  # Positive rates make feasibility monotone up to the end cap. A cost minimizer
  # can have no removable block. Descending rates also shorten the search.
  order = sorted(range(len(items)), key=lambda i: -items[i][1])
  counts = [0] * len(items)

  def visit(start, ends, rate, biggest, smallest):
    if rate >= 200 and rate - biggest >= 100:
      # Deleting a smallest block is the least reduction in the two guarantees.
      if rate - smallest < 200 or rate - smallest - biggest < 100:
        yield (100 * ends + rate, tuple(counts))
      return
    for k in range(start, len(order)):
      i = order[k]
      width, size, stock = items[i]
      if counts[i] < stock and ends + width <= 24:
        counts[i] += 1
        yield from visit(k, ends + width, rate + size, max(biggest, size), size)
        counts[i] -= 1

  return sorted(visit(0, 0, 0, 0, 0))


@lru_cache(maxsize=1024)
def optimum(items):
  choices = frontier(items)
  best = witness = None
  examined = 0
  for i, (cost, a) in enumerate(choices):
    if best is not None and 2 * cost >= best:
      break
    for j in range(i, len(choices)):
      other, b = choices[j]
      if best is not None and cost + other >= best:
        break
      examined += 1
      if all(x + y <= row[-1] for x, y, row in zip(a, b, items, strict=True)):
        best = cost + other
        witness = tuple(u for pair in zip(a, b, strict=True) for u in pair)
        break
  return best, witness, len(choices), examined


def solve(rule):
  value, vector, count, pairs = optimum(key(rule["observed"]))
  winner = None if vector is None else dict(plan=list(vector))
  return dict(contract=pin(rule), value=value, frontier=count, pairs=pairs, witness=pin(winner)), winner


def prove(rule, certificate):
  truth, winner = solve(rule)
  if winner is None or pin(truth) != pin(certificate) or calculate(rule, winner) != truth["value"]:
    raise ValueError("Invalid two-plane certificate")
  return truth["value"]
