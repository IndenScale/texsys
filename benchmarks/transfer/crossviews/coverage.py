"""Count firmware declarations conditional on unambiguous source binding. Unknown metadata stays unknown."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from enrollment import ledger, check, file_sha, fingerprint, save, p, indexed  # noqa:E402

POOL = "sha256:caf12d144b709bdf1e94a49215d8477b03c61d70f43380d1ef2124d86e671321"
ENGINE = "sha256:12ab7f4c753bab64ff4a32fdf470491c76890c3095a92c563f2853daba20b6c4"
STUDIES = {
  "dev": "sha256:e05baa04dc52f803433eccfbee3806273ed84c07feb7f2acaacfce40b89b5e3f",
  "first": "sha256:eddf61c6ac21a22c05d1c308df2f97b79b4a063f8d339537bbf5a3695d1ccb28",
  "second": "sha256:075a2505669bbb063d99bf7b07091720f9f96d9f0093a9b2c2bdc6e101ec3edd",
}


def dimensions(info):
  pins = info.get("matrix_pins")
  wiring = "+".join(sorted(pins)) if type(pins) is dict and pins else "unknown"
  split = info.get("split", {}).get("enabled")
  return dict(
    processor=info.get("processor") or "unknown",
    diode=info.get("diode_direction") or "unknown",
    pins=wiring,
    split={True: "declared_yes", False: "declared_no", None: "unknown"}[split],
    errors=info["parse_errors"],
    warnings=info["parse_warnings"],
  )


def features(home, pool, ref, row):
  data = pool["groups"][ref]
  if len(data["firmware"]) != 1:
    check("task" not in row, "Ambiguous firmware")
    return None
  identifier = data["firmware"][0]
  entry = pool["members"]["qmk"][identifier]
  source = home / "catalog/qmk" / (entry["token"] + ".json")
  check(file_sha(source) == entry["view"] and ledger(source)["key"] == row["usb"], "Changed firmware record")
  result = dimensions(ledger(source)["metadata"])
  if "task" in row:
    check(not result["errors"] and not result["warnings"], "Unresolved firmware issue")
  result.update(view=entry["view"], raw=entry["raw"], firmware=identifier, layout=data["layout"])
  return result


def stats(rows):
  verified = [v for v in rows if v.get("task")]
  observed = [v for v in rows if v["observed"]]
  unique = [v for v in rows if v["paired"] == 1]
  factors = {}
  for field in ("processor", "pins", "split", "diode"):
    vals = {}
    for scope, cohort in (("single", unique), ("observed", observed), ("verified", verified)):
      vals[scope] = dict(Counter(v["firmware"][field] for v in cohort))
    factors[field] = vals
  for field in ("matrix", "multiple"):
    parts = {}
    for scope, cohort in (("observed", observed), ("verified", verified)):
      parts[scope] = dict(
        Counter(
          "x".join(map(str, v["matrix"])) if field == "matrix" else "several" if v["configs"] > 1 else "single"
          for v in cohort
        )
      )
    factors[field] = parts
  return dict(
    summary=p.count(rows),
    categories=factors,
    profiles=len({fingerprint(v["sizes"]) for v in verified}),
    matrix_types=len(factors["matrix"]["verified"]),
    min_keys=min(min(v["sizes"]) for v in verified),
    max_keys=max(max(v["sizes"]) for v in verified),
  )


def run(home):
  check(file_sha(home / "pool.json") == POOL, "Changed source")
  pool = ledger(home / "pool.json")
  check(fingerprint(p.source_batch.freeze(p.Collection(indexed, home, POOL))) == ENGINE, "Changed evaluator")
  panels = {}
  evidence = {}
  complete = {}
  known = set()
  for stage, pin in STUDIES.items():
    folder = home / ("indexed-" + stage)
    path = folder / "study.json"
    check(file_sha(path) == pin, "Changed study")
    study = ledger(path)
    check(study["engine"] == ENGINE and study["pool"] == POOL and study["split"] == stage, "Wrong study")
    current = {k: dict(row, firmware=features(home, pool, k, row)) for k, row in study["groups"].items()}
    stats_here = stats(list(current.values()))
    check(stats_here["summary"] == study["summary"], "Stage disagreement")
    added = {v["form"] for v in current.values() if "task" in v} - known
    items = [k for k, v in current.items() if v.get("form") in added]
    panels[stage] = dict(**stats_here, novel_classes=len(added), novel_groups=len(items), new=sorted(added))
    known |= added
    check(current.keys().isdisjoint(complete), "Split leakage")
    complete.update(current)
    evidence.update({k: r["firmware"] for k, r in current.items() if r["firmware"]})
  check(complete.keys() == pool["groups"].keys(), "Incomplete coverage")
  all_groups = stats(list(complete.values()))
  check(all_groups["summary"]["classes"] == len(known), "Class union mismatch")
  doc = dict(
    format="texsys.press.coverage/1",
    method=file_sha(Path(__file__)),
    studies=STUDIES,
    pool=POOL,
    engine=ENGINE,
    panels=panels,
    all_groups=all_groups,
    firmware=evidence,
  )
  print(save(home / "reach.json", doc), all_groups["summary"], flush=True)


if __name__ == "__main__":
  p1 = ArgumentParser(description=__doc__)
  p1.add_argument("home", type=Path)
  run(p1.parse_args().home.resolve())
