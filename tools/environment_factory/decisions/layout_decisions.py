"""Exact upward-closed sheet domains and structural restrictions on the two-copy stock problem."""

from functools import lru_cache
from hashlib import sha256
import numpy as np
from texsys.evidence import canonical_json_digest as pin
from decision_baselines import span
import cut_bound

GRID = np.arange(-116, 117)
OFF_AXIS = (GRID[:, None] != 0) & (GRID[None, :] != 0)


def ensure(ok, note):
  if not ok:
    raise ValueError(note)


def allocation(facts):
  # The only unrestricted extra choices for a fixed position are larger sheet sizes.
  values = np.zeros((4, 233, 233), dtype="<u4")
  for q, forbidden in enumerate(facts["forbidden"]):
    w = np.array([span(facts, 0, q, int(x)) for x in GRID])
    h = np.array([span(facts, 1, q, int(y)) for y in GRID])
    active = (w <= 580) & (h[:, None] <= 580) & ((w <= 420) | (h[:, None] <= 420))
    for low, high, *intervals in forbidden:
      for left, right in zip(intervals[::2], intervals[1::2], strict=True):
        y = max(0, 116 + low)
        x = max(0, 116 + left)
        if y <= 116 + high and x <= 116 + right:
          active[y : min(233, 117 + high), x : min(233, 117 + right)] = False
    values[q] = np.where(active, w + 1024 * h[:, None], 0)
  return values


def compare_grid(grid, facts):
  # Independent certificate routine works with integral center spans and bitsets.
  masks = np.zeros_like(grid)
  for q, y, h, bits, widths in cut_bound.allowed(*cut_bound.key(facts)):
    key = (q, y + 116)
    widths = bandwidth(tuple(widths))
    legal = np.unpackbits(np.frombuffer(bits.to_bytes(30, "little"), dtype=np.uint8), bitorder="little")[:233].astype(
      bool
    )
    masks[key][legal] = 1024 * h + widths[legal]
  ensure(np.array_equal(grid, masks), "Shift or sheet threshold disagreement")


@lru_cache(maxsize=512)
def bandwidth(groups):
  data = np.zeros(233, dtype=np.int32)
  for val, bits in groups:
    while bits:
      data[(bits & -bits).bit_length() - 1] = val
      bits &= bits - 1
  return data


def shape(grid):
  return pin(["clearcut", "sha256:" + sha256(grid.tobytes()).hexdigest()])


def minimum(sheet):
  area = (sheet % 1024) * (sheet // 1024)
  idx = int(np.argmin(np.where(sheet > 0, area, 2**30)))
  if not sheet.flat[idx]:
    return None
  y, x = divmod(idx, 233)
  return (int(area.flat[idx]), x - 116, y - 116, int(sheet.flat[idx] % 1024), int(sheet.flat[idx] // 1024))


def action(q, z):
  return dict(plan=[q, *z[1:]])


def ordinal(n):
  unique = sorted({v for v in n if v is not None})
  return [None if x is None else unique.index(x) for x in n]


def changes(task, grid, best):
  # One-step causal witnesses. q/dx/dy have no direct score term with W,H fixed.
  def result(a, b, idx, sign):
    u = task.grade(dict(plan=a))
    v = task.grade(dict(plan=b))
    ensure([i for i in range(5) if a[i] != b[i]] == [idx] and u["status"] == "pass", "Bad held-fixed comparison")
    ensure(
      v["status"] == "fail" if sign == "hard" else v["status"] == "pass" and v["value"] != u["value"],
      "Ineffective alternative",
    )
    return dict(
      start=a, altered=b, first=u["decision"], second=v["decision"], values=[u["value"], v["value"]], effect=sign
    )

  out = {}
  for i, label in enumerate(("q", "dx", "dy")):
    if i == 0:
      witness = None
      for q in range(1, 4):
        diff = grid[0] != grid[q]
        if not diff.any():
          continue
        y, x = divmod(int(diff.argmax()), 233)
        for a, b in ((0, q), (q, 0)):
          wa, ha = int(grid[a, y, x] % 1024), int(grid[a, y, x] // 1024)
          wb, hb = int(grid[b, y, x] % 1024), int(grid[b, y, x] // 1024)
          if wa and (not wb or wb > wa or hb > ha):
            v = [x - 116, y - 116, wa, ha]
            witness = result([a, *v], [b, *v], i, "hard")
            break
        ensure(witness, "Different conditional domains need a witness")
        break
      out[label] = witness
    else:
      v = list(best)
      for x in (116, -116):
        v[i] = x
        if task.grade(dict(plan=v))["status"] == "fail":
          out[label] = result(best, v, i, "hard")
          break
      ensure(label in out, "Need an infeasible axis move")
  for i, label in ((3, "width"), (4, "height")):
    v = list(best)
    v[i] -= 1
    out[label] = result(best, v, i, "hard")
    w, h = grid % 1024, grid // 1024
    s = w if i == 3 else h
    other = h if i == 3 else w
    able = (s > 0) & (s < 580) & ((s < 420) | (other <= 420))
    witness = None
    if able.any():
      q, y, x = (int(n) for n in np.unravel_index(able.argmax(), grid.shape))
      v = [q, x - 116, y - 116, int(w[q, y, x]), int(h[q, y, x])]
      z = v.copy()
      z[i] += 1
      witness = result(v, z, i, "quality")
    out[label + "_quality"] = witness
  return out


def analyse(task, grid, scores):
  ensure(task.form == shape(grid), "Wrong exact feasible domain")
  rows = []
  for q, plane in enumerate(grid):
    for cross in (False, True):
      optimum = minimum(np.where(OFF_AXIS == cross, plane, 0))
      if optimum is None:
        rows.append(None)
        continue
      report = task.grade(action(q, optimum))
      ensure(report["status"] == "pass" and report["value"] == optimum[0], "Unverified restricted layout")
      rows.append(report)
  mins = [None if z is None else z["value"] for z in rows]
  best = min((r for r in rows if r), key=lambda r: r["value"])
  ensure(best["value"] == task.best, "Wrong layout optimum")
  axis = min((v for v in mins[::2] if v), default=None)
  if not scores["informed"]["timeout"]:
    ensure(
      axis == scores["informed"]["value"] or (axis is None and scores["informed"]["status"] == "fail"),
      "Axis solver missed a placement",
    )
  blind = scores["blind"]["choice"]["plan"]
  q, x, y = blind[:3]
  val = grid[q, y + 116, x + 116]
  corrected = task.grade(dict(plan=[q, x, y, int(val % 1024), int(val // 1024)])) if val else None
  if scores["blind"]["status"] == "pass":
    ensure(corrected and corrected["value"] <= scores["blind"]["value"], "Cannot tighten feasible panel")
  ranks = ordinal(mins)
  turn_best = [min((k for k in mins[2 * j : 2 * j + 2] if k is not None), default=None) for j in range(4)]
  return dict(
    order=ranks,
    conditional=rows,
    orientations=turn_best,
    orientation_order=ordinal(turn_best),
    requires_rotation=turn_best[0] != task.best,
    requires_both_axes=axis != task.best,
    requires_clearance_search=scores["simple"]["value"] != task.best,
    fixed_tightened=corrected,
    action_effect=changes(task, grid, best["choice"]["plan"]),
  )
