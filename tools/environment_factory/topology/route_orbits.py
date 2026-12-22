"""Aggregate single-bank transfer layouts before any loads are known. Remove bank labels, never primary direction."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import permutations, product

EDGES = tuple((a, b) for a in range(3) for b in range(3) if a != b)
RENAME = tuple(tuple(EDGES.index((s[i], s[j])) for i, j in EDGES) for s in permutations(range(3)))


def valid(counts):
  if len(counts) != len(EDGES) or any(type(i) is not int or i < 0 for i in counts):
    raise ValueError("Six nonnegative directed connection counts required")


def orbit(counts):
  valid(counts)
  return min(tuple(counts[i] for i in sigma) for sigma in RENAME)


def support(counts):
  valid(counts)
  return orbit(tuple(int(i > 0) for i in counts))


def sum_rows(rows):
  if not rows:
    raise ValueError("Missing pairs")
  for row in rows:
    valid(row)
  return tuple(map(sum, zip(*rows, strict=True)))


@dataclass(frozen=True)
class Ports:
  devices: int
  low: int
  high: int
  installed: int
  surviving: int

  def __post_init__(self):
    if not (
      all(type(k) is int and k >= 0 for k in vars(self).values())
      and 3 <= self.devices <= 128
      and 0 <= self.low <= self.high <= self.devices
    ):
      raise ValueError("Invalid equipment bounds")

  def accepts(self, counts):
    valid(counts)
    if sum(counts) != self.devices:
      return False
    for k in range(3):
      normal = sum(x for x, (a, _) in zip(counts, EDGES, strict=True) if a == k)
      installed = sum(x for x, ends in zip(counts, EDGES, strict=True) if k in ends)
      arrivals = [x for x, (_, b) in zip(counts, EDGES, strict=True) if b == k]
      if not (
        self.low <= normal <= self.high and installed <= self.installed and normal + max(arrivals) <= self.surviving
      ):
        return False
    return True


def original(n):
  return Ports(n, 0, (n + 2) // 3, (2 * n + 2) // 3, n)


def metering(n):
  if type(n) is not int or n not in (6, 7, 8):
    raise ValueError("Out of test scope")
  return Ports(n, 2, 3, n, 4)


def directed(spec):
  """Parameterization by the three primary counts and three independent binary splits."""
  lo, hi = spec.low, spec.high
  n = spec.devices
  for p in range(max(lo, n - 2 * hi), min(hi, n - 2 * lo) + 1):
    for q in range(max(lo, n - p - hi), min(hi, n - p - lo) + 1):
      t = n - p - q
      for i, j, k in product(range(p + 1), range(q + 1), range(t + 1)):
        # Normal group plus installed reverse ends. Single isolation moves one edge only.
        if max(p + j + k, q + i + t - k, t + p - i + q - j) > spec.installed:
          continue
        if max(p + max(j, k), q + max(i, t - k), t + max(p - i, q - j)) > spec.surviving:
          continue
        yield (i, p - i, j, q - j, k, t - k)


@lru_cache(maxsize=64)
def options(spec):
  labels = 0
  reduced = {}
  for vector in directed(spec):
    if not spec.accepts(vector):
      raise ValueError("Incorrect port algebra")
    labels += 1
    representative = orbit(vector)
    reduced[representative] = reduced.get(representative, 0) + 1
  for vector, size in reduced.items():
    equivalents = {tuple(vector[i] for i in perm) for perm in RENAME}
    if size != len(equivalents):
      raise ValueError("Incomplete relabeling")
  return labels, tuple(sorted(reduced)), tuple(sorted({support(counts) for counts in reduced}))
