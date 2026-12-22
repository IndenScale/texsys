"""Reconstruct placements from the KiCad contour and both DXF faces. Keep rejected neighbors for conservatism tests."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from functools import lru_cache
import sys
import multiprocessing

import shapely as sh
from shapely.affinity import rotate, translate

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import profile_traces as views  # noqa:E402
from profile_traces import vp, bridge, read, check, sign, file_sha, digest  # noqa:E402
from texsys.evidence import canonical_json_digest as pin  # noqa:E402
import panel_limit as kernel  # noqa:E402
import panel_bound as proof  # noqa:E402
from texsys.environments.verify import Rejected  # noqa:E402

BATCHES = {
  "dev": "sha256:d93ea6813155799db0fb48fad7a59fbbe12509906bcb963de067c4760386be32",
  "first": "sha256:1f7c94b6069964a48130ebc6ff443763a4b14c649746cef7b83e8c698d9be69e",
  "second": "sha256:c12d11f4accb96c6b2ad929ccda892790d4e9777ae4d650deb1679dd3de010e5",
}
METHOD = "sha256:8c2d71f9581546bf377cdb4c4dfe3dffb4d8a81f6197a48556fe54480a0d713d"
BLIND = "sha256:5a92684548b8d59a646f794f390b3c0ff60db62e289cbf9cc9b1a2f962026ea0"


def reconstruct(folder, key, stamp, row):
  check(stamp == read(folder / "observed.json"), "Changed trace")
  item = bridge.observation(folder, key, stamp["engine"])
  raw = (folder / "edges.dxf").read_bytes()
  n = len(item["holes"])
  dxf = vp.cf.P.drawing(raw)
  primary = vp.projected(vp.cf.curves(vp.cf.transformed(dxf), 1, vp.cf.FINE), n)
  second = vp.projected(vp.cf.alternative(raw, 1), n)
  polygons = [vp.topology([item["outer"], *item["holes"]], 1e-6), primary.face, second.face]
  evidence = row["audit"]
  check([digest(p.wkb) for p in polygons] == evidence["views"], "Different outlines")
  facts = row["facts"]
  f = evidence["features"]
  w, h = 5 * facts["cols"], 5 * len(facts["rows"])
  x, y = (c / 1e6 for c in f["origin_nm"])
  angle = f["quarter_ccw"]
  a, b = (h, w) if angle % 2 else (w, h)
  center = x + a / 2, y + b / 2
  canonical = [
    rotate(translate(sh.Polygon(v.exterior), -center[0], -center[1]), 90 * angle, origin=(0, 0)) for v in polygons
  ]
  return canonical, w, h


def clearance(copies, w, h, plan):
  q, x, y, width, height = plan
  dx, dy = 5 * x, 5 * y
  a, b = (h, w) if q % 2 else (w, h)
  left = (width - max(w, dx + a) - min(0, dx)) / 2
  bottom = (height - max(h, dy + b) - min(0, dy)) / 2
  fixed = [translate(p, left + w / 2, bottom + h / 2) for p in copies]
  moved = [translate(rotate(p, 90 * q, origin=(0, 0)), left + dx + a / 2, bottom + dy + b / 2) for p in copies]
  xmin, ymin, xmax, ymax = sh.total_bounds(fixed + moved)
  edge = float(min(xmin, ymin, width - xmax, height - ymax))
  gap = float(sh.distance(sh.geometry.GeometryCollection(fixed), sh.geometry.GeometryCollection(moved)))
  # All nine pairs of views contribute. Never credit free space inside an aperture.
  valid = edge >= 7 and gap >= 2 and 50 <= min(width, height) <= 420 and max(width, height) <= 580
  return dict(edge_nm=round(edge * 1e6), gap_nm=round(gap * 1e6), within_nominal=bool(valid))


def variants(p):
  for idx in [3, 4]:
    v = p.copy()
    v[idx] -= 1
    yield "trim_" + str(idx), v
  for idx in [1, 2]:
    if p[idx]:
      v = p.copy()
      v[idx] += 1 if v[idx] < 0 else -1
      yield "slide_" + str(idx), v
  yield "stack", [0, 0, 0, *p[3:]]


def one(args):
  key, folder, stamp, row, meta, extra = args
  copies, w, h = reconstruct(folder, key, stamp, row)
  rule = dict(field="keyboard", family="twinpanel", observed=row["facts"], study=kernel.TERMS)
  kernel.validate(rule)
  check(row["audit"]["contract"] == vp.fingerprint(row["facts"]), "Stale grid")

  @lru_cache(maxsize=64)
  def test(plan):
    p = list(plan)
    cost = proof.calculate(rule, dict(plan=p))
    try:
      checks, quality = kernel.assess(rule, p)
    except Rejected:
      check(cost is None, "Domain mismatch")
      return dict(status="fail", reason="outside_domain")
    check(cost == (quality["value"] if quality else None), "Mismatched public and private decision")
    info = clearance(copies, w, h, p)
    if cost is not None:
      check(
        info["within_nominal"] and info["gap_nm"] >= 2199995 and info["edge_nm"] >= 7099995,
        "Approved contour collision",
      )
      check(meta["value"] <= cost, "Better-than-bound submission")
    return dict(
      status="pass" if quality else "fail",
      cost=cost,
      failures=[d["rule"] for d in checks if d["status"] != "pass"],
      **info,
    )

  opt = meta["plan"]
  candidates = {"bound": opt, **dict(variants(opt)), **extra}
  if meta["box"]:
    candidates["rectangle"] = meta["box"][1:]
  evidence = {}
  for label, plan in candidates.items():
    if type(plan) is not list or len(plan) != 5 or not all(type(x) is int for x in plan):
      evidence[label] = dict(status="indeterminate", reason="not_a_placement")
    else:
      evidence[label] = dict(test(tuple(plan)), plan=plan)
  check(
    evidence["bound"]["cost"] == meta["value"] and not evidence["stack"]["within_nominal"],
    "Bound does not check or stack survived",
  )
  return key, evidence


def replay(w, part, review, workers):
  root = w / "sheets"
  g = w / "geometry" / (part + ".json")
  q = w / "profiles" / (part + ".json")
  path = root / (part + ".json")
  check(
    file_sha(path) == BATCHES[part]
    and file_sha(root / "method.json") == METHOD
    and file_sha(w / "blind/dev.json") == BLIND,
    "Unregistered study",
  )
  stamp = read(path)
  check(stamp["geometry"] == file_sha(g) and file_sha(q) == stamp["native"], "Changed geometry")
  native, geo = read(q), read(g)
  config = w / "geometry/controls.json"
  check(file_sha(config) == stamp["control"] and read(config)["tools"] == views.method(), "Unverified CAD closure")
  model = {}
  if review:
    m = w / ("trial-" + part) / "audit/review.json"
    check(file_sha(m) == review, "Changed actions")
    doc = read(m)
    check(doc["protocol"] == METHOD, "Foreign model run")
    block = doc["groups"][part]
    model = block["actions"].copy()
    model_root = m.parent.parent / "model" / part
    data = model_root / "run.json"
    check(
      all(block["parents"][role]["trace"] == file_sha(data) for role in ("direct", "program")),
      "Different model observations",
    )
    runs = read(data)["results"]
  fixed = read(w / "blind/dev.json")["goals"]["pass"]["choices"][0]["plans"][0]
  subjects = []
  for k, r in stamp["group"]["entries"].items():
    if not r.get("task"):
      continue
    extra = {"development_blind": fixed}
    for role, a in model.pop(r["task"], {}).items():
      if role in {"direct", "program", "blind_sheet", "box", "parallel", "constant"}:
        if role in {"direct", "program"}:
          trial = runs[role][r["task"]]
          idx = a["original_index"]
          check(idx == trial.get("submission"), "Submission drift")
          obj = None
          if idx is not None:
            obj = read(model_root / role / r["task"] / str(idx) / "design.json")
            check(pin(obj) == trial["turns"][idx - 1]["candidate"], "Changed design")
        else:
          obj = a["choice"]
        extra["model_" + role] = obj["plan"] if type(obj) is dict and obj.keys() == {"plan"} else None
    subjects.append((k, w / "profiles" / part / k[7:], native["records"][k], geo["records"][k], r["metrics"], extra))
  check(not model, "Unmatched responses")
  with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as pool:
    entries = dict(pool.map(one, subjects, chunksize=4))
  by = {}
  for name in sorted({k for r in entries.values() for k in r}):
    rows = [r[name] for r in entries.values() if name in r]
    passed = [v for v in rows if v["status"] == "pass"]
    by[name] = dict(
      rows=len(rows),
      states=dict(Counter(v["status"] for v in rows)),
      approved_collision=sum(not v["within_nominal"] for v in passed),
      min_gap_nm=min((v["gap_nm"] for v in passed), default=None),
      min_edge_nm=min((v["edge_nm"] for v in passed), default=None),
      rejected_nominal=sum(v["status"] == "fail" and v.get("within_nominal", False) for v in rows),
    )
  return dict(
    format="texsys.vector.check/1",
    phase=part,
    release=BATCHES[part],
    blind=BLIND,
    review=review,
    method=file_sha(Path(__file__)),
    controls=stamp["control"],
    summary=by,
    results=entries,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=BATCHES)
  p.add_argument("--review")
  p.add_argument("--workers", type=int, choices=range(1, 11), default=6)
  a = p.parse_args()
  w = a.home.resolve()
  r = replay(w, a.phase, a.review, a.workers)
  print(sign(w / "vectors" / (a.phase + (".json" if a.review else "-base.json")), r), r["summary"]["bound"])
