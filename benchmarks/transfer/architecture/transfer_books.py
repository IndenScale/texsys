"""Freeze the intake, compare whole books and audit material and decision denominators."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import sys
import shutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import optical as eye  # noqa:E402
from optical import SOURCE, ROOT, base, check, file_sha, fingerprint, save, SPLITS  # noqa:E402
import corridors as c  # noqa:E402
from fabric_tables import source_batch, grouped, lib  # noqa:E402
from before_books import read, factory, ENTRY  # noqa:E402

sys.path[:0] = [str(HERE.parent), str(HERE.parent / "telemetry")]
import paired_quality as paired  # noqa:E402

ORIGINALS = {
  "dev": "sha256:5517296000b69ceb0628d28d9aee958622532d2c1ba1e9ce7fdc50f10966d8df",
  "first": "sha256:b49252dddff1f4636060d09feffcf3c4ec187430f7242bdbaaf8143b98a51c88",
  "second": "sha256:fcbad1a061c1d1e58f267090da96575231c2f76c98bd89a1a38c87632b7fa895",
}
ENGINE = "sha256:3cb5c28d1a27d8fc46cffd67a2b560dfa70ce7115d90c3da08dc5b873c5de723"
DEV = "sha256:4632bd486010f90b2db3a415172d7a06169c4e7c71a5cdbf3c4baaa9f1fd2517"
FACTORY = lib.ROOT / "tools/environment_factory/architecture"


def register(home):
  paths = [HERE / f for f in ("method.md", "table_view.mjs", "VisibleText.swift", "block_audit.py")]
  paths.extend([Path(m.__file__) for m in (eye, base, base.s)])
  paths.extend([Path(__file__), FACTORY / "test_corridors.py"])
  for split in SPLITS:
    driver = c.Reading(c, home, split)
    check(fingerprint(source_batch.freeze(driver)) == ENGINE, "Changed measurement")
    check(file_sha(home / "earlier" / (split + "-pins.json")) == ORIGINALS[split], "Changed portfolio")
  driver = c.Reading(c, home, "dev")
  folder = home / "dev-zero"
  grouped.trusted(driver, home / "raw/dev", folder, DEV)
  plans = {}
  counts = Counter()
  for p in (folder / "batch/release/parts").glob("*/packet.json"):
    item = read(p)
    plan = item["choices"]["reference"]
    ident = fingerprint(plan)
    counts[ident] += 1
    plans[ident] = plan
  best = min(counts, key=lambda k: (-counts[k], k))
  return dict(
    format="texsys.corridor.study/1",
    entry=ENTRY,
    compiler=ENGINE,
    old=ORIGINALS,
    library=SOURCE,
    development=DEV,
    assets={str(f.relative_to(ROOT)): file_sha(f) for f in paths},
    baseline=plans[best],
    support=counts[best],
    model=paired.settings(c.proof),
  )


def valid(home, pin):
  p = home / "method.json"
  check(pin and file_sha(p) == pin and register(home) == read(p), "Different evaluation")
  return read(p)


def history(home, phase):
  panel, raw, index = base.material(home, base.library(home, SOURCE), phase)
  past = home / "earlier"
  artifact = past / (phase + "-pins.json")
  check(file_sha(artifact) == ORIGINALS[phase], "Prior run changed")
  d = read(artifact)
  check(
    d["manifest"] == fingerprint(index)
    and d["engine"] == ENTRY
    and d["exposure"] == SOURCE
    and d["groups"] == sorted(panel)
    and d["replayed"]
    and d["method"] == file_sha(Path(base.__file__)),
    "Old experiment failed",
  )
  run = factory.trusted(past / phase, d["receipt"])
  factory.derive.validate_source(raw, read(run / "plan.json"))
  prior = {r["source"]: r for r in read(run / "report.json")["groups"].values()}
  return panel, raw, prior


def release(home, phase):
  return home / ("fabric-" + phase)


def apply(driver, raw, dest, previous=None):
  return grouped.build(driver, raw, dest, ENGINE, previous)


def collect(home, phase):
  registry, raw, previous = history(home, phase)
  folder = release(home, phase)
  stamps = read(folder / "receipt.json")
  driver = c.Reading(c, home, phase)
  grouped.trusted(driver, raw, folder, stamps["content"])
  manifest = read(folder / "projection/report.json")
  timing = read(folder / "timing.json")
  if manifest["projections"]:
    fixed = folder / "batch/release"
    solves = read(fixed / "report.json")
    costs = read(folder / "batch/timing.json")
  else:
    solves = dict(tasks={}, subjects={})
    costs = {}
  rows = {}
  alerts = Counter()
  for name, book in sorted(registry.items()):
    values = rows[name] = dict(
      wanted=book["total"],
      available=book["available"],
      prior=previous.get(name),
      status="indeterminate",
      reason="unreceived",
      claims={},
    )
    if not book["available"]:
      continue
    key = grouped.name(name)
    state = manifest["sources"][key]
    check(previous[name]["files"] == book["available"] and state["status"] != "error", "Incomplete registration")
    values.update(status=state["status"], reason=state["blocker"], projection_ms=timing["sources"][key]["ms"])
    evidence = read(folder / "projection/sources" / (source_batch.key(key) + ".json")).get("audit")
    if not evidence:
      check(not state["objects"], "Missing attestation")
      continue
    check(evidence["book"] == name and len(evidence["files"]) == book["available"], "Lost a page")
    values.update(
      evidence=fingerprint(evidence),
      projected=len(state["objects"]),
      conflicts=evidence["blocked"],
      charts=[
        {k: v[k] for k in ("location", "origin", "shape", "structure", "reason", "rows") if k in v}
        for v in evidence["projection"].values()
      ],
    )
    alerts.update(evidence["blocked"])
    for obj in state["objects"]:
      sid = obj["subject"]
      result = solves["subjects"][sid]
      flow = evidence["claims"][obj["member"]]
      check(
        result["admission"] == obj["admission"] and result["observation"] == fingerprint(flow["facts"]),
        "Changed declared quantities",
      )
      claim = values["claims"][obj["member"]] = dict(
        **flow,
        subject=sid,
        stage=result["stage"],
        status=result["admission"],
        work=costs["measurements"][sid],
        blocker=result.get("blocker"),
      )
      if obj["task"]:
        issued = solves["tasks"][obj["task"]]
        check(issued["source"] == sid and issued["contract"] == result["contract"], "Unbound execution")
        claim.update(
          task=obj["task"],
          representative=issued["representative"],
          form=issued["form"],
          metrics=result["metrics"],
          controls=result["controls"],
        )
    if values["status"] != "pass" and not values["reason"]:
      values["reason"] = "no_qualified_case"
  check(sum(bool(v["available"]) for v in rows.values()) == manifest["files"], "Group loss")
  cases = [v for r in rows.values() for v in r["claims"].values()]
  passed = [v for v in cases if v.get("task")]
  reps = [v for v in passed if v["representative"] == v["task"]]
  check(len(passed) == manifest["tasks"] and len(reps) == manifest["classes"], "Bad release")
  summary = dict(
    registered=len(rows),
    acquired=sum(v["wanted"] == v["available"] for v in rows.values()),
    files=sum(v["available"] for v in rows.values()),
    requests=sum(v["wanted"] for v in rows.values()),
    before=sum(int(r["verified"]) for r in previous.values()),
    facts=sum(bool(v["claims"]) for v in rows.values()),
    issued=sum(v["status"] == "pass" for v in rows.values()),
    failures=dict(Counter(v["reason"] for v in rows.values() if v["reason"])),
    alerts=dict(alerts),
    claims=len(cases),
    tasks=len(passed),
    classes=len(reps),
    controls=sum(v["controls"] for v in passed),
    stages=dict(Counter(v["stage"] for v in cases)),
    blocked=dict(Counter(v["blocker"] for v in cases if v["blocker"])),
    recalculation={
      k: sum(v["metrics"]["ablations"][k]["rejected"] for v in reps)
      for k in ("area_only", "mass_only", "nominal", "normal_only")
    },
    reuse=len(passed),
    dedicated_admitted=0,
    product_release=False,
  )
  return dict(
    format="texsys.corridor.outcomes/1",
    phase=phase,
    engine=ENGINE,
    source=SOURCE,
    prior=ORIGINALS[phase],
    receipt=stamps["content"],
    seal=file_sha(folder / "receipt.json"),
    groups=rows,
    summary=summary,
    ms=timing["total_ms"],
    pack_ms=costs.get("harbor_ms"),
    seconds_human=None,
  )


def publish(home, phase, pin):
  valid(home, pin)
  _, raw, _ = history(home, phase)
  driver = c.Reading(c, home, phase)
  out = release(home, phase)
  if not out.exists():
    apply(driver, raw, out)
  observed = collect(home, phase)
  if phase == "dev":
    check(observed["receipt"] == DEV, "Changed development")
  with TemporaryDirectory(dir=home) as tmp:
    fresh = apply(driver, raw, Path(tmp) / "fresh")
    check(fresh["content"] == observed["receipt"], "Changed upon re-reading")
  check(collect(home, phase) == observed, "Drift")
  record = dict(policy=pin, cold=True, **observed)
  print(save(home / (phase + "-result.json"), record), record["summary"], flush=True)


def reopen(home, phase, pin, stamp):
  valid(home, pin)
  path = home / (phase + "-result.json")
  check(
    stamp and file_sha(path) == stamp and read(path) == dict(policy=pin, cold=True, **collect(home, phase)),
    "Outcome drift",
  )
  return read(path)


def marginal(home, phase, pin, stamp):
  obs = reopen(home, phase, pin, stamp)
  records = obs["groups"]
  costs = []
  original = home / "raw" / phase
  driver = c.Reading(c, home, phase)
  with TemporaryDirectory(dir=home) as tmp:
    area = Path(tmp)
    raw = area / "raw"
    prior = None
    for k in sorted(records, key=fingerprint):
      if not records[k]["available"]:
        continue
      start = perf_counter()
      shutil.copytree(original / k, raw / k)
      copy = (perf_counter() - start) * 1000
      dest = area / k
      info = apply(driver, raw, dest, prior)
      key = grouped.name(k)
      report = read(dest / "projection/report.json")["sources"][key]
      check(report["status"] == records[k]["status"] and info["cached"] == len(costs), "Invalid incremental receipt")
      timing = read(dest / "timing.json")
      costs.append(
        dict(
          key=k,
          status=report["status"],
          new_ms=timing["sources"][key]["ms"],
          build_ms=timing["total_ms"],
          copy_ms=copy,
          total_ms=1000 * (perf_counter() - start),
          inventory=info["content"],
          reused=info["cached"],
          published=info["classes"],
        )
      )
      prior = dest, info["content"]
    check(prior and prior[1] == obs["receipt"], "Marginal receipt differs from cold result")
  data = dict(parent=stamp, human_seconds=None, rows=costs, median_ms=median(v["total_ms"] for v in costs))
  print(save(home / (phase + "-cost.json"), data), data["median_ms"], flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("register", "study", "marginal"))
  p.add_argument("--phase", choices=SPLITS)
  p.add_argument("--pin")
  p.add_argument("--stamp")
  a = p.parse_args()
  root = a.home.resolve()
  if a.action == "register":
    print(save(root / "method.json", register(root)))
  elif a.action == "study":
    publish(root, a.phase, a.pin)
  else:
    marginal(root, a.phase, a.pin, a.stamp)
