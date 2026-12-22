"""Diagnose false rejections against the independent vector support at the registered press center."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from math import floor
import multiprocessing
import sys

import numpy as np
import shapely as sh

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cut_vectors as audit  # noqa:E402
from cut_vectors import profiles, old, check, file_sha, sign, signed, study, PHASES, Rejected, pin  # noqa:E402


def spans(bounds, q, frame, uv, axis):
  # Bounds are in mm, centered in the original untrimmed frames. Press center is fixed by the existing drawing.
  x0, y0, x1, y1 = bounds
  al, ah = ((x0, x1), (y0, y1))[axis]
  bl, bh = (((x0, x1), (y0, y1)), ((-y1, -y0), (x0, x1)), ((-x1, -x0), (-y1, -y0)), ((y0, y1), (-x1, -x0)))[q][axis]
  j = (axis + q) % 2
  half_a, half_b = (frame[z] * 2.5 for z in (axis, j))
  step = study.CELLS * 5.0 + half_b - half_a
  c = half_a - uv[axis] / 1000
  d = half_b - uv[j] / 1000
  center = (np.maximum(c, step + d) + np.minimum(-c, step - d)) / 2

  def need(lower, upper):
    radius = np.maximum(center - lower, upper - center)
    return np.maximum(50, np.ceil(2 * (radius + 7.05 - 1.0e-8))).astype(np.int32)

  physical = need(np.minimum(al, step + bl), np.maximum(ah, step + bh))

  def outward(val):
    return np.ceil(val * 1e6) / 1e6

  conservative = need(np.minimum(-outward(-al), step - outward(-bl)), np.maximum(outward(ah), step + outward(bh)))
  cached = study.minimum(frame[axis], uv[axis], frame[j], uv[j])
  check((physical <= conservative).all() and (conservative <= cached).all(), "Nonconservative support")
  return physical, conservative, cached


def minimum(facts, bounds):
  results = [None, None, None]
  differences = [0, 0]
  for q in range(4):
    cells = ~study.exclusion(facts["forbidden"][q])
    xs, ys = (spans(bounds, q, facts["frame"], facts["inset_um"], k) for k in range(2))
    for method, (x, y) in enumerate(zip(xs, ys, strict=True)):
      a, b = x[None, :], y[:, None]
      active = cells & (a <= 580) & (b <= 580) & ((a <= 420) | (b <= 420))
      if method < 2:
        differences[method] += int((active & ((a != xs[-1][None, :]) | (b != ys[-1][:, None]))).sum())
      if active.any():
        area = np.where(active, a * b, np.iinfo(np.int32).max)
        j, i = np.unravel_index(area.argmin(), area.shape)
        best = [int(area[j, i]), q, int(study.CELLS[i]), int(study.CELLS[j]), int(x[i]), int(y[j])]
        if results[method] is None or best < results[method]:
          results[method] = best
  return results, differences


def one(item):
  src, facts, metrics, record = item
  faces, w, h = old.reconstruct(*src[:4])
  bounds = sh.total_bounds(faces)
  raw = [
    (size / 2 - max(abs(lo), abs(hi))) * 1000 for size, lo, hi in [(w, bounds[0], bounds[2]), (h, bounds[1], bounds[3])]
  ]
  uv = facts["inset_um"]
  check([floor(v - 0.001) for v in raw] == uv, "Wrong outward rounding")
  recipe = study.recipe(facts)
  rejected = {}
  plans = 0
  for key, r in record["results"].items():
    plan = r.get("plan")
    if not plan:
      continue
    try:
      checks, merit = study.kernel.assess(recipe, plan)
    except Rejected:
      check(r["status"] != "pass", "Invalid plan passed")
      continue
    plans += 1
    check((merit is not None) == (r["status"] == "pass"), "Changed decision")
    if merit is None and r["within_margin"]:
      v = audit.clearance(faces, w, h, uv, plan)
      check(v["within_margin"] and v["gap_nm"] == r["gap_nm"] and v["edge_nm"] == r["edge_nm"], "Changed vector review")
      failed = {c["rule"]: c["value"] for c in checks if c["status"] == "fail"}
      rejected[key] = dict(plan=plan, failed=failed, edge_nm=v["edge_nm"], gap_nm=v["gap_nm"])
  sol, delta = minimum(facts, bounds)
  check(sol[2][0] == metrics["value"], "Wrong sealed optimum")
  for candidate in sol[:2]:
    v = audit.clearance(faces, w, h, uv, candidate[1:])
    check(v["within_margin"], "Support estimate differs from direct geometry")
  return src[1], dict(
    geometry=pin(facts),
    decisions=plans,
    threshold=rejected,
    exact=sol[0],
    nanometers=sol[1],
    original=sol[2],
    different=delta,
    guard_nm=[round((a - b) * 1000, 5) for a, b in zip(raw, uv, strict=True)],
  )


def version():
  paths = [
    Path(__file__),
    Path(audit.__file__),
    Path(study.__file__),
    Path(study.kernel.__file__),
    Path(old.__file__),
    Path(profiles.field.__file__),
    HERE / "threshold.md",
  ]
  return {p.name: file_sha(p) for p in paths}


def run(w, phase, n):
  policy = version()
  root = w / "cuts"
  evidence = HERE.parent / "evidence/transfer-35/cuts/vectors" / (phase + ".json")
  mark = file_sha(evidence)
  validation = signed(root / "vectors" / evidence.name, mark)
  issue = signed(root / "release" / evidence.name, validation["release"])
  cut = signed(root / evidence.name, issue["fields"])
  refs, items = profiles.inputs(w, phase)
  report = validation["records"]
  group = issue["group"]["entries"]
  check(
    refs == cut["inputs"]
    and report.keys() == group.keys() == items.keys()
    and validation["program"] == policy["cut_vectors.py"],
    "Incomplete input",
  )
  work = []
  for k in sorted(group):
    row = cut["records"][k]
    check(row["status"] == "pass" and pin(row["facts"]) == row["verification"]["record"], "Wrong geometry")
    work.append((items[k], row["facts"], group[k]["metrics"], report[k]))
  with ProcessPoolExecutor(n, mp_context=multiprocessing.get_context("spawn")) as pool:
    results = dict(pool.map(one, work, chunksize=4))
  check(report.keys() == results.keys() and policy == version(), "Missing decision")
  counts = Counter()
  for r in results.values():
    counts["files"] += 1
    counts["plans"] += r["decisions"]
    counts["rejected_margin"] += len(r["threshold"])
    for i, key in enumerate(("exact", "nanometers")):
      counts[key + "_better"] += int(r[key][0] < r["original"][0])
      counts[key + "_changes"] += r["different"][i]
      counts[key + "_sources"] += int(r["different"][i] > 0)
  print(
    phase,
    sign(
      root / "edge" / evidence.name,
      dict(
        format="texsys.support.audit/1",
        controls=policy,
        origin=mark,
        phase=phase,
        records=results,
        summary=dict(counts),
      ),
    ),
    counts,
    flush=True,
  )


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("--workers", type=int, choices=range(1, 9), default=4)
  a.add_argument("--phase", choices=PHASES, nargs="+", default=PHASES)
  p = a.parse_args()
  for phase in p.phase:
    run(p.home.resolve(), phase, p.workers)
