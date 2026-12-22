"""Independent exact check of a portfolio lower bound using inclusion and disjointness on dense action sets."""

from functools import lru_cache


def subsets_minimal(rows):
  """If one obligation implies another, keep only the stronger one."""
  keep = []
  for m in sorted(set(rows), key=lambda x: (x.bit_count(), x)):
    if all(n & ~m for n in keep):
      keep.append(m)
  return tuple(keep)


def actions(mask):
  while mask:
    low = mask & -mask
    yield low
    mask -= low


def covers_required(allowed, claim, limit=250000):
  """True iff meeting every nonempty obligation needs at least claim distinct actions.

  A branch fixes one action covering the tightest unfulfilled obligation. Two actions
  can share a branch exactly when their residual obligations coincide. Strictly larger
  residual sets cannot produce a smaller cover. No external solver is used.
  """
  if type(claim) is not int or claim < 0 or not allowed or any(type(v) is not int or v <= 0 for v in allowed):
    raise ValueError("Invalid hitting-set query")
  states = 0

  @lru_cache(maxsize=None)
  def search(rows, needed):
    nonlocal states
    states += 1
    if states > limit:
      raise TimeoutError("Coverage bound unresolved")
    if not needed:
      return True
    if len(rows) < needed:
      return False
    # A collection of disjoint acceptable-answer sets gives an immediate bound.
    used = 0
    n = 0
    for m in rows:
      if not used & m:
        used |= m
        n += 1
    if n >= needed:
      return True
    # Enumerate every way of covering the obligation with fewest alternatives.
    # Residuals are indexed by rows, not columns, and preserve the sorted order.
    remain = (1 << len(rows)) - 1
    options = {a: remain for a in actions(rows[0])}
    for i, row in enumerate(rows):
      for a in actions(row & rows[0]):
        options[a] ^= 1 << i
    for sub in subsets_minimal(options.values()):
      if not search(tuple(rows[t.bit_length() - 1] for t in actions(sub)), needed - 1):
        return False
    return True

  lower = search(subsets_minimal(allowed), claim)
  return lower, states


def certified(group, threshold, plans):
  if (
    type(threshold) is not int
    or not 0 <= threshold <= 100
    or not group
    or not plans
    or len({tuple(p) for p in plans}) != len(plans)
  ):
    raise ValueError("Missing or repeated actions")
  keys = {a: j for j, (_, a) in enumerate(group[0].catalogue)}
  selected = 0
  for action in plans:
    if tuple(action) not in keys or any(type(v) is not int for v in action):
      raise ValueError("Unknown action")
    selected |= 1 << keys[tuple(action)]
  rows = []
  for p in group:
    if p.catalogue != group[0].catalogue:
      raise ValueError("Unaligned design catalogues")
    ok = 0
    costs = []
    for j, (value, _) in enumerate(p.catalogue):
      if (p.accepted >> j) & 1:
        costs.append(value)
    best = min(costs)
    if best != p.best:
      raise ValueError("Inconsistent objective")
    for j, (value, _) in enumerate(p.catalogue):
      if (p.accepted >> j) & 1 and value * threshold <= 100 * best:
        ok |= 1 << j
    if not selected & ok:
      raise ValueError("Target not covered")
    rows.append(ok)
  proven, states = covers_required(rows, len(plans))
  if not proven:
    raise ValueError("Smaller portfolio exists")
  return dict(minimum=len(plans), states=states)
