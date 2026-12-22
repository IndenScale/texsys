"""Increment a single held-out registry, time its reissue and challenge all provenance layers."""

from __future__ import annotations
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from copy import copy
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pilot  # noqa:E402
from pilot import check, ledger, save, file_sha  # noqa:E402
from enrollment import grouped, old  # noqa:E402
import sealed_views as sealed  # noqa:E402

SALT = "texsys/dual/21/marginal/"


def invalid(f):
  try:
    f()
  except ValueError as exc:
    return str(exc)
  raise ValueError("A modified evidence layer survived")


def contamination(worker, raw, out, pin, entry, scratch):
  task = entry["task"]
  packet = out / "batch/release/parts" / entry["source_id"] / "packet.json"
  record = ledger(packet)
  proposal = scratch / "design.json"
  save(proposal, record["choices"]["reference"])

  def official():
    return worker.score(raw, out, pin, task, proposal)

  original = official()
  check(original["status"] == "pass" and original["efficiency"]["rewards"]["at_bound"] == 1, "A valid replay failed")
  phantom = scratch / "phantom.json"
  save(phantom, record["choices"]["alias"])
  alias = worker.score(raw, out, pin, task, phantom)
  check(alias["status"] == "fail" and not alias["efficiency"]["quality_available"], "Rewarded alias")
  results = {"alias": alias["decision"]["digest"], "original": original["decision"]["digest"]}
  locations = ledger(out / "projection/report.json")["sources"]
  group = next(
    k
    for k in worker.driver.groups
    if any(o["task"] == task for o in locations.get(grouped.name(k), {}).get("objects", []))
  )
  name = worker.driver.groups[group]["layout"]
  row = worker.driver.members["via"][name]
  src = raw / group / sealed.address(row)
  for tag, path in [("original_material", src), ("solved_packet", packet)]:
    previous = path.read_bytes()
    try:
      path.write_bytes(previous + b" ")
      results[tag] = invalid(official)
      if path == src:
        results["increment"] = invalid(lambda: worker.build(raw, scratch / "altered", (out, pin)))
    finally:
      path.write_bytes(previous)
  with TemporaryDirectory(dir=scratch) as tmp:
    peer = copy(worker)
    peer.root = Path(tmp)
    fake = peer.root / "catalog" / "via" / (row["token"] + ".json")
    fake.parent.mkdir(parents=True)
    fake.write_bytes(b"{}")
    # Prove that the selected view is checked. Isolate a real subject in a scratch directory.
    spot = scratch / "subset"
    shutil.copytree(raw / group, spot / group)
    results["decoded"] = invalid(lambda: peer.check(spot))
    check("decoded" in results["decoded"], "Wrong rejection path")
  check(official() == original, "Could not reproduce the original after restoring inputs")
  return results


def run(home, stage, pin):
  _, studies = pilot.cohort(home, stage, pin)
  records = studies["indexed"]["groups"]
  pool = old.bound(home)
  sources = {k: home / "raw" / name / k for name, items in old.collections(pool, stage).items() for k in items}
  choice = sorted(records, key=lambda k: sha256((SALT + k).encode()).digest())[:12]
  rows = []
  worker = sealed.Study(home)
  with TemporaryDirectory(dir=home) as tmp:
    area = Path(tmp)
    raw = area / "raw"
    for group in sorted(sources.keys() - set(choice)):
      shutil.copytree(sources[group], raw / group)
    prior = None
    for n, group in enumerate([None, *choice]):
      out = area / str(n)
      t0 = perf_counter()
      if group:
        shutil.copytree(sources[group], raw / group)
      t1 = perf_counter()
      item = worker.build(raw, out, prior)
      t2 = perf_counter()
      worker.verify(raw, out, item["content"])
      t3 = perf_counter()
      prior = out, item["content"]
      report = ledger(out / "projection/report.json")
      costs = ledger(out / "timing.json")
      batch = ledger(out / "batch/timing.json")
      check(
        len(report["sources"]) == len(sources) - len(choice) + n and not item["decisions"].get("error"), "Omitted group"
      )
      check(costs["reused"] == (len(report["sources"]) - 1 if group else 0), "Broken material cache")
      hit = records[group] if group else {}
      detail = costs["sources"][grouped.name(group)] if group else {}
      if group:
        check(
          not detail["cached"] and report["sources"][grouped.name(group)]["status"] == hit["status"],
          "New arrival drift",
        )
      entry = dict(
        label=group,
        count=len(report["sources"]),
        documents=hit.get("documents"),
        status=hit.get("status"),
        reason=hit.get("reason"),
        task=hit.get("task"),
        receipt=item["content"],
        copy_ms=(t1 - t0) * 1000,
        build_ms=(t2 - t1) * 1000,
        verify_ms=(t3 - t2) * 1000,
        total_ms=(t3 - t0) * 1000,
        reused=costs["reused"],
        cached=len(batch["cached"]),
        harbor_ms=batch["harbor_ms"],
        input_ms=detail.get("ms"),
        work=batch["measurements"].get(hit.get("source_id")),
      )
      rows.append(entry)
      print(stage, n, group, item["classes"], round(entry["total_ms"], 2), flush=True)
    fresh = worker.build(raw, area / "cold")
    check(fresh["content"] == prior[1], "Cold and growing cohorts differ")
    check(
      all(r["status"] == report["sources"][grouped.name(g)]["status"] for g, r in records.items()),
      "Different decision after bulk submission",
    )
    seed = next(v for v in records.values() if "task" in v)
    attacks = contamination(worker, raw, prior[0], prior[1], seed, area)
  numbers = [a["total_ms"] for a in rows[1:]]
  stamp = save(
    home / (stage + "-insertions.json"),
    dict(
      format="texsys.views.reissue/1",
      method=file_sha(Path(__file__)),
      guard=file_sha(Path(sealed.__file__)),
      policy=pilot.POLICY,
      stage=stage,
      observations=pin,
      engine=sealed.ENGINE,
      salt=SALT,
      steps=rows,
      attacks=attacks,
      cold=fresh,
      seconds_human=None,
      median_ms=median(numbers),
      range_ms=[min(numbers), max(numbers)],
    ),
  )
  print(stamp, attacks, median(numbers), flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("stage", choices=("first", "second"))
  parser.add_argument("pin")
  a = parser.parse_args()
  run(a.home.resolve(), a.stage, a.pin)
