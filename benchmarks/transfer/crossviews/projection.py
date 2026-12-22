"""Batch both historical intake and physical correspondence on identical original document sets."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/crossviews")]
import portfolio_before as old  # noqa:E402
import press  # noqa:E402
from paired_input import Collection, grouped, source_batch, check, load, file_sha, fingerprint  # noqa:E402
from readers import save  # noqa:E402

PREVIOUS = {
  "dev": "sha256:13033201a82492cd993abc47051c9e24711f52f3679b5d4cf184af6d30b60ac0",
  "first": "sha256:75cdf86b245674e172666a7fcafa894d10a1f7386c481160f73ddd514b2ac0a1",
  "second": "sha256:807c901a9179622aa6f7e186aeec3ec0cd77a7f4ff2c7728f4b8e3258b141e79",
}
RIGID = "sha256:94a93c1bd95763a6bd293b8464b182f2edb306551cfce16604a2bd429f078299"


def ledger(path):
  return load(path, max_bytes=128 << 20)


def roster(work, step):
  panel = old.bound(work)
  index = work / "earlier" / (step + "-pins.json")
  check(file_sha(index) == PREVIOUS[step], "Unrecognized prior run")
  meta = load(index)
  check(
    meta["method"] == file_sha(Path(old.__file__)) and meta["sources"] == old.PANEL and meta["tool"] == old.ENTRY,
    "Another process",
  )
  batches = old.collections(panel, step)
  check(meta["batches"].keys() == batches.keys(), "Missing source shard")
  return panel, batches, meta["batches"]


def earlier(work, name, doc, subjects, receipt):
  location = old.verify(work, name, doc, subjects, receipt)
  report = ledger(location / "report.json")
  records = {row["source"]: row for row in report["groups"].values()}
  check(records.keys() == subjects.keys() and not report["product_release"], "Changed prior coverage")
  return records


def breakdown(dest, subjects, prior, pool, version):
  manifest = ledger(dest / "projection/report.json")
  costs = ledger(dest / "timing.json")
  package = ledger(dest / "batch/release/report.json") if manifest["projections"] else {}
  measures = ledger(dest / "batch/timing.json") if package else {}
  records = {}
  for ref, group in subjects.items():
    name = grouped.name(ref)
    row = manifest["sources"][name]
    detail = ledger(dest / "projection/sources" / (source_batch.key(name) + ".json"))["audit"]
    previous = prior[ref]
    origin = pool["members"]["via"][group["layout"]]
    files = previous["records"].get("declaration", {})
    check(
      row["status"] != "error"
      and detail["record"] == ref
      and detail["paired"] == len(group["firmware"])
      and previous["files"] == 1 + len(group["firmware"]),
      "Unresolved result",
    )
    summary = records[ref] = dict(
      raw=row["raw"],
      audit=fingerprint(detail),
      previous=dict(
        issues=previous["issues"],
        observed=previous["observed"],
        solved=previous["solved"],
        verified=previous["verified"],
        scoped=sum(v["verified"] for v in files.values()),
        all=previous["files"] == sum(v["verified"] for v in files.values()),
      ),
      extraction_ms=costs["sources"][name]["ms"],
      documents=previous["files"],
      usb=origin["key"],
      vendor=origin["vid"],
      family=origin["family"],
      prior=origin["prior"],
      paired=detail["paired"],
      switch_sets=detail["logical"],
      fitted=detail["geometric"],
      configs=detail["confirmed"],
      conflicts=detail.get("conflicts", {}),
      observed=row["admission"] == "pass",
      status=row["status"],
      reason=row.get("blocker"),
    )
    if len(group["firmware"]) == 1:
      firmware = pool["members"]["qmk"][group["firmware"][0]]
      summary.update(prior_any=origin["prior"] or firmware["prior"], board=firmware["raw"], parent=firmware["family"])
    if "macros" in detail:
      summary.update(macros=detail["macros"], toggles=detail.get("groups"), theoretical=detail.get("choices"))
    if not row["objects"]:
      check(not summary["observed"] and detail["confirmed"] == 0, "Missing aligned task")
      continue
    check(len(row["objects"]) == 1 and detail["confirmed"] > 0, "Split or partial observation")
    generated = row["objects"][0]
    sid = generated["subject"]
    target = package["subjects"][sid]
    snapshot = ledger(dest / "projection/data" / generated["file"])
    check(
      snapshot["engine"] == version
      and snapshot["dependency"] == summary["audit"]
      and fingerprint(snapshot["body"]["facts"]) == detail["coordinates"],
      "Disconnected observation",
    )
    values = snapshot["body"]["facts"]
    summary.update(
      matrix=values["matrix"],
      sizes=[len(row) for row in values["variants"]],
      source_id=sid,
      coordinates=detail["coordinates"],
      stage=target["stage"],
      timing=measures["measurements"][sid],
      reason=target.get("blocker"),
    )
    if generated["task"] is not None:
      task = generated["task"]
      item = package["tasks"][task]
      check(
        item["contract"] == target["contract"]
        and item["source"] == sid
        and target["admission"] == row["status"] == "pass",
        "Unregistered instrument",
      )
      summary.update(
        controls=target["controls"],
        metrics=target["metrics"],
        contract=target["contract"],
        form=target["form"],
        task=task,
        representative=item["representative"],
      )
  check(
    len(records) == manifest["files"] and sum("task" in r for r in records.values()) == manifest["tasks"],
    "Incorrect source counts",
  )
  return records, dict(cold_ms=costs["total_ms"], harbor_ms=measures.get("harbor_ms"), human_seconds=None)


def count(rows):
  passed = [v for v in rows if v["status"] == "pass"]
  single = [v for v in rows if v["paired"] == 1]
  viewed = [v for v in rows if v["observed"]]
  confirmed = [v for v in rows if v["previous"]["all"] and v["paired"] == 1]

  def distinct(key, items):
    return len({r[key] for r in items if r.get(key) is not None})

  def tally(key, items=rows):
    return sum(bool(x.get(key)) for x in items)

  return dict(
    groups=len(rows),
    documents=sum(r["documents"] for r in rows),
    addressable=distinct("usb", rows),
    vendors=distinct("vendor", rows),
    previous={k: sum(row["previous"][k] for row in rows) for k in ("observed", "solved", "verified", "scoped", "all")},
    single=len(single),
    both_prior=len(confirmed),
    both_matched=tally("observed", confirmed),
    both_missed=len(confirmed) - tally("observed", confirmed),
    logical=tally("switch_sets"),
    fitted=tally("fitted"),
    observed=len(viewed),
    multiple=sum(row["configs"] > 1 for row in rows),
    variants=sum(r["configs"] for r in rows),
    plans=distinct("coordinates", rows),
    compiled=sum(r.get("stage") in ("compiled", "solved", "verified") for r in rows),
    verified=len(passed),
    failed=dict(Counter(r["reason"] for r in rows if r["status"] != "pass")),
    errors=sum(r["status"] == "error" for r in rows),
    classes=distinct("form", passed),
    boards=distinct("board", passed),
    suppliers=distinct("vendor", passed),
    matched_vendors=distinct("vendor", viewed),
    admitted_usb=distinct("usb", passed),
    new_pairs=sum(not g["prior_any"] for g in passed),
    vendor_families=distinct("family", passed),
    parent_families=distinct("parent", passed),
    carryover=tally("prior", passed),
    reuse=len(passed),
    specific=0,
    admitted_variants=sum(v["configs"] for v in passed),
    controls=sum(v["controls"] for v in passed),
    swaps=sum("address_position_swap" in v["conflicts"] for v in rows),
    published=sum(v["task"] == v["representative"] for v in passed),
    product_release=False,
  )


def build(work, step, folder, tool, engine, registration):
  panel, batches, pins = roster(work, step)
  wrapper = Collection(tool, work, old.PANEL)
  check(fingerprint(source_batch.freeze(wrapper)) == engine, "Changed evaluator")
  folder.mkdir(exist_ok=True, parents=True)
  shards = {}
  records = {}
  for name, subjects in batches.items():
    earlier_rows = earlier(work, name, panel, subjects, pins[name])
    src = work / "raw" / name
    dest = folder / name
    begin = perf_counter()
    if not dest.exists():
      grouped.build(wrapper, src, dest, engine)
    pin = load(dest / "receipt.json")["content"]
    grouped.trusted(wrapper, src, dest, pin)
    with TemporaryDirectory(dir=folder) as tmp:
      check(grouped.build(wrapper, src, Path(tmp) / "b", engine)["content"] == pin, "Unstable cold reading")
    rows, elapsed = breakdown(dest, subjects, earlier_rows, panel, engine)
    check(records.keys().isdisjoint(rows), "Repeated membership")
    records.update(rows)
    stats = count(list(rows.values()))
    shards[name] = dict(
      content=pin, seal=file_sha(dest / "receipt.json"), summary=stats, timing=elapsed, cold_match=True
    )
    print(name, stats["groups"], stats["observed"], stats["verified"], round(perf_counter() - begin, 3), flush=True)
  summary = count(list(records.values()))
  check(not summary["errors"] and summary["groups"] == panel["summary"][step]["count"], "Initial population lost")
  report = dict(
    format="texsys.views.study/1",
    method=file_sha(Path(__file__)),
    split=step,
    registry=registration,
    pool=old.PANEL,
    engine=engine,
    initial=PREVIOUS[step],
    groups=records,
    shards=shards,
    summary=summary,
  )
  print(save(folder / "study.json", report), summary, flush=True)
  return report


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("folder")
  a = p.parse_args()
  root = a.work.resolve()
  build(root, "dev", root / a.folder, press, RIGID, None)
