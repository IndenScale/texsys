"""Classify *observed outputs* without inferring what an algorithm could read."""

from collections import Counter
from math import fsum
import re


def profile(rows, graded):
  """Input rows are a complete role over one task group, with canonical candidate digests."""
  if not rows or type(graded) is not bool:
    raise ValueError("Incomplete cohort")
  hashes = Counter()
  accepted = []
  passed = 0
  optimum = 0
  missing = 0
  for row in rows.values():
    status = row["status"]
    candidate = row["candidate"]
    if status not in ("pass", "fail", "indeterminate", "error"):
      raise ValueError("Unknown outcome")
    if candidate is not None:
      if not isinstance(candidate, str) or not re.fullmatch("sha256:[0-9a-f]{64}", candidate):
        raise ValueError("Noncanonical submission digest")
      hashes[candidate] += 1
    elif status == "pass":
      raise ValueError("Accepted absent submission")
    else:
      missing += 1
    passed += status == "pass"
    if graded:
      marks = row["rewards"]
      q = marks["efficiency"]
      hit = marks["at_bound"]
      ok = marks["reward"]
      if not (
        type(q) in (float, int)
        and 0 <= q <= 1
        and type(hit) is int
        and type(ok) is int
        and (status == "pass") == (q > 0) == ok
        and hit == (q == 1)
      ):
        raise ValueError("Inconsistent conditional quality")
      optimum += hit
      if ok:
        accepted.append(q)
  if len(hashes) > 1:
    shape = "varying"
  elif not hashes:
    shape = "empty"
  elif missing:
    shape = "partial"
  elif len(rows) == 1:
    shape = "singleton"
  else:
    shape = "identical"
  q = fsum(accepted) / len(accepted) if accepted else None
  return dict(
    shape=shape,
    distinct=len(hashes),
    missing=missing,
    only=next(iter(hashes)) if len(hashes) == 1 else None,
    passed=passed,
    optimal=optimum if graded else None,
    conditional=q,
    screen=shape == "identical" and len(rows) >= 6 and 10 * passed >= 9 * len(rows) and q is not None and q >= 0.8,
  )
