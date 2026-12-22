"""Reconstruct full vector placements for paired changes, neighboring cuts and every saved model submission."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
import multiprocessing
import sys

import shapely as sh
from shapely.affinity import rotate, translate

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clearance_runs as profiles  # noqa:E402
from clearance_runs import old, check, file_sha, read, sign  # noqa:E402
from cut_inputs import study, signed, policy, PHASES  # noqa:E402
from texsys.environments.verify import Rejected  # noqa:E402
from texsys.evidence import canonical_json_digest as pin  # noqa:E402


VERSIONS = dict(
  dev="sha256:d98662b46a17f59ae96ab86e6b1a404979e7762ae7fbc3f5da0aa0d5642f8cf6",
  first="sha256:4c95989da8b86cb933fbc8c84bf5e7cc5abb5931694c2dc69547ea80c2d400a7",
  second="sha256:ae37d41a38525c8713dfa9c589fb1c133361cf3133c455edb6fefee2ebe7d544",
)
ISSUER = "sha256:97e58f8600e20fb35e1b7129b59e63b55ab76033a5df8f67e8111c809ce2bbec"
PROTOCOL = "sha256:be1caeabc1c94b256f12b8d711cd48bc65a371adf8ac019ff3bb95db9aa4817e"


def clearance(faces, width, height, delta, plan):
  q, x, y, a, b = plan
  # Work in the reference center frame throughout. Widths and insets are known independently of the submitted sheet.
  v, u = delta
  w, h, s, t = (height, width, u, v) if q % 2 else (width, height, v, u)
  dx = 5 * x + (w - width) / 2
  dy = 5 * y + (h - height) / 2
  shifted = [translate(rotate(f, 90 * q, origin=(0, 0)), dx, dy) for f in faces]

  def offset(span, margin, second, inset, step):
    c = span / 2 - margin / 1000
    d = second / 2 - inset / 1000
    return (max(c, step + d) + min(-c, step - d)) / 2

  cx = offset(width, v, w, s, dx)
  cy = offset(height, u, h, t, dy)
  left, bottom, right, top = sh.total_bounds([*faces, *shifted])
  edge = min(a / 2 - (cx - left), a / 2 - (right - cx), b / 2 - (cy - bottom), b / 2 - (top - cy))
  distances = sh.distance(sh.GeometryCollection(faces), sh.GeometryCollection(shifted))
  gap = float(min(first.distance(second) for first in faces for second in shifted))
  check(abs(distances - gap) < 1.0e-7, "Aggregate distance differs from nine calls")
  press = 50 <= min(a, b) <= 420 and max(a, b) <= 580
  return dict(
    gap_nm=round(gap * 1e6),
    edge_nm=round(edge * 1e6),
    within_nominal=bool(press and edge >= 7 and gap >= 2),
    within_margin=bool(press and edge >= 7.05 - 1e-8 and gap > 2.1),
  )


def plans(earlier, actions, metrics, blind):
  result = {"bound": metrics["plan"], **dict(old.variants(metrics["plan"])), "fixed": blind}
  for key, r in earlier.items():
    result["old_" + key] = r.get("plan")
  result.update(actions)
  return result


def verify(job):
  (folder, k, receipt, geo, phase), facts, metrics, versions, actions, blind = job
  faces, w, h = old.reconstruct(folder, k, receipt, geo)
  rule = study.recipe(facts)
  check([w, h] == [5 * n for n in facts["frame"]], "Changed frame")
  optimum = study.proof.solve(rule)[0]
  check(all(optimum[k] == metrics[k] for k in ("value", "placements", "ties")), "Changed optimum")

  @lru_cache(maxsize=128)
  def decide(p):
    values = list(p)
    cost = study.proof.calculate(rule, dict(plan=values))
    try:
      checks, quality = study.kernel.assess(rule, values)
    except Rejected:
      check(cost is None, "Different domains")
      return dict(status="fail", reason="outside_domain", plan=values)
    check((quality["value"] if quality else None) == cost, "Recheck disagrees")
    evidence = clearance(faces, w, h, facts["inset_um"], values)
    if cost is not None:
      check(evidence["within_margin"] and cost >= metrics["value"], "Approved geometry outside safety limits")
    return dict(
      status="pass" if cost is not None else "fail",
      plan=values,
      cost=cost,
      failures=[v["rule"] for v in checks if v["status"] != "pass"],
      **evidence,
    )

  details = {}
  for label, p in plans(versions, actions, metrics, blind).items():
    row = dict(status="indeterminate", reason="not_a_placement")
    if type(p) is list and len(p) == 5 and all(type(v) is int for v in p):
      row = decide(tuple(p))
    details[label] = row
  check(details["bound"]["cost"] == metrics["value"] and not details["stack"]["within_nominal"], "Invalid controls")
  for key, item in versions.items():
    check(
      item["status"] != "pass" or details["old_" + key]["status"] == "pass", "Lost a previously admissible placement"
    )
  return k, dict(phase=phase, results=details)


def raw(w, phase, review, card):
  root = w / "cuts" / ("trial-" + phase)
  audit = signed(root / "audit/review.json", review)
  inputs = signed(root / "input.json", audit["inputs"])
  check(
    audit["protocol"] == inputs["method"] == PROTOCOL and inputs["study"] == card["group"]["release"], "Foreign run"
  )
  records = audit["groups"][phase]
  by_name = {r["task"]: k for k, r in card["group"]["entries"].items() if r.get("task")}
  folder = root / "model" / phase
  path = folder / "run.json"
  check(all(file_sha(path) == records["parents"][role]["trace"] for role in ("direct", "program")), "Trace changed")
  reported = read(path)["results"]
  actions = {}
  for case, blocks in records["actions"].items():
    key = by_name[case]
    check(card["group"]["entries"][key]["contract"] == inputs["units"][case]["contract"], "Changed assignment")
    actions[key] = {}
    for role, a in blocks.items():
      if role in {"direct", "program"}:
        trial = reported[role][case]
        check(trial.get("submission") == a["original_index"], "Unregistered output")
        for i, t in enumerate(trial["turns"], 1):
          choice = None
          if t.get("candidate"):
            obj = read(folder / role / case / str(i) / "design.json")
            check(t["index"] == i and pin(obj) == t["candidate"], "Substituted answer")
            if type(obj) is dict and obj.keys() == {"plan"}:
              choice = obj["plan"]
          actions[key][f"attempt_{role}_{i}"] = choice
          if i == a["original_index"]:
            actions[key]["model_" + role] = choice
        actions[key].setdefault("model_" + role, None)
      elif role in ("constant", "prior_blind", "fitted_blind", "parallel", "envelope", "oracle", "nop"):
        design = a.get("choice")
        actions[key]["model_" + role] = (
          design.get("plan") if type(design) is dict and design.keys() == {"plan"} else None
        )
  check(actions.keys() == {by_name[k] for k in inputs["links"]["bindings"]}, "Unmatched model input")
  return actions


def run(w, phase, release, review, n):
  header = signed(w / "cuts/protocol.json", PROTOCOL)
  check(policy(w) == signed(w / "cuts/policy.json", ISSUER), "Evaluator changed")
  card = signed(w / "cuts/release" / (phase + ".json"), release)
  check(card["phase"] == phase and card["policy"] == ISSUER, "Changed task generation")
  source = signed(w / "cuts" / (phase + ".json"), card["fields"])
  refs, items = profiles.inputs(w, phase)
  check(refs == source["inputs"] and source["records"].keys() == items.keys(), "Different input population")
  check(profiles.method(w) == read(w / "cuts/reader.json"), "Changed geometry adapters")
  previous = {}
  submitted = {}
  if phase == "archived":
    check(not review, "No new historical trials")
    for sub, stamp in VERSIONS.items():
      cohort = signed(w.parent / "links32/vectors" / (sub + ".json"), stamp)
      check(
        cohort["phase"] == sub
        and cohort["release"] == old.BATCHES[sub]
        and not previous.keys() & cohort["results"].keys(),
        "Inconsistent historical review",
      )
      previous.update(cohort["results"])
    check(previous.keys() == items.keys(), "Earlier decision missing")
  else:
    submitted = raw(w, phase, review, card)
  entries = card["group"]["entries"]
  todo = [
    (
      items[k],
      source["records"][k]["facts"],
      row["metrics"],
      previous.get(k, {}),
      submitted.get(k, {}),
      header["blind"]["choice"]["plan"],
    )
    for k, row in entries.items()
    if row.get("task")
  ]
  with ProcessPoolExecutor(max_workers=n, mp_context=multiprocessing.get_context("spawn")) as jobs:
    records = dict(jobs.map(verify, todo, chunksize=2))
  check(len(records) == len(todo), "Loss in parallel execution")
  stats = {}
  for name in sorted({k for v in records.values() for k in v["results"]}):
    rows = [r["results"][name] for r in records.values() if name in r["results"]]
    good = [r for r in rows if r["status"] == "pass"]
    stats[name] = dict(
      rows=len(rows),
      states=dict(Counter(r["status"] for r in rows)),
      approved_collision=sum(not v["within_nominal"] for v in good),
      outside_margin=sum(not v["within_margin"] for v in good),
      min_gap_nm=min((v["gap_nm"] for v in good), default=None),
      min_edge_nm=min((v["edge_nm"] for v in good), default=None),
      rejected_nominal=sum(v["status"] == "fail" and v.get("within_nominal", False) for v in rows),
      rejected_margin=sum(v["status"] == "fail" and v.get("within_margin", False) for v in rows),
    )
  response = dict(
    format="texsys.clearance.review/1",
    phase=phase,
    protocol=PROTOCOL,
    release=release,
    review=review,
    program=file_sha(Path(__file__)),
    previous=VERSIONS if previous else None,
    records=records,
    summary=stats,
  )
  print(sign(w / "cuts/vectors" / (phase + ".json"), response), stats["bound"], flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=PHASES)
  p.add_argument("release")
  p.add_argument("--review")
  p.add_argument("--workers", type=int, choices=range(1, 10), default=5)
  a = p.parse_args()
  run(a.home.resolve(), a.phase, a.release, a.review, a.workers)
