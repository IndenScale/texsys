"""Retain a finite set of cases giving exactly the same decisions on a monotone design lattice.

A case judge returns all feasible integer point indices. A separate search examines an
entire population for one design. Failed points have explicit counterexamples. The
coordinatewise minimal surviving points certify all remaining decisions by monotonicity.
"""

from itertools import product


class Lattice:
  def __init__(self, *axes):
    if not axes or any(not a or tuple(sorted(set(a))) != tuple(a) for a in axes):
      raise ValueError("Expected nonempty, strictly increasing axes")
    volume = 1
    for a in axes:
      volume *= len(a)
    if volume > 65536:
      raise ValueError("Design volume limit")
    self.points = tuple(product(*axes))
    self.keys = frozenset(range(volume))
    self.below = []
    self.above = []
    for i, x in enumerate(self.points):
      lo = []
      hi = []
      stride = 1
      for v, axis in reversed(list(zip(x, axes, strict=True))):
        if v != axis[0]:
          lo.append(i - stride)
        if v != axis[-1]:
          hi.append(i + stride)
        stride *= len(axis)
      self.below.append(tuple(lo))
      self.above.append(tuple(hi))

  def verify(self, good):
    if not good <= self.keys or any(j not in good for i in good for j in self.above[i]):
      raise ValueError("Judge is not increasing over the declared lattice")

  def basis(self, good):
    self.verify(good)
    return [i for i in sorted(good) if not any(j in good for j in self.below[i])]


def reduce_cases(lattice, count, first, admit, counterexamples, budget=32):
  """Use exact separation over all cases. The first case is retained to anchor the study scale."""
  if not 0 <= first < count or not 1 <= count <= 65536:
    raise ValueError("Case inventory")
  allowed = lattice.keys
  kept = []
  probes = {}
  history = []
  witness = first
  while True:
    if len(kept) >= budget:
      raise OverflowError("Case budget")
    valid = frozenset(admit(witness))
    lattice.verify(valid)
    if any((witness in failed) == (i in valid) for i, failed in probes.items()):
      raise ValueError("Inconsistent witness judgement")
    if witness in kept or (kept and allowed <= valid):
      raise ValueError("Counterexample did not exclude any design")
    kept.append(witness)
    prior = allowed
    allowed = prior & valid
    if not allowed:
      raise LookupError("No common feasible design")
    boundary = lattice.basis(allowed)
    cover = {}
    for i in boundary:
      if i not in probes:
        failed = frozenset(counterexamples(lattice.points[i]))
        if any(type(j) is not int or not 0 <= j < count for j in failed):
          raise ValueError("Counterexample outside population")
        probes[i] = failed
      if probes[i].intersection(kept):
        raise ValueError("Separation and individual verdict disagree")
      for index in probes[i]:
        cover[index] = cover.get(index, 0) + 1
    history.append(
      dict(
        case=witness, removed=len(prior - allowed), remaining=len(allowed), minimal=len(boundary), contested=len(cover)
      )
    )
    if not cover:
      return dict(
        cases=kept,
        steps=history,
        minimal=boundary,
        checks={str(i): len(p) for i, p in sorted(probes.items())},
        passing=len(allowed),
      ), allowed
    witness = min(cover, key=lambda j: (-cover[j], j))
