"""Reconcile immutable dossier editions, keeping failed extractions and independent checks in the denominator."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from census import dossier, file_sha, load, fingerprint, require, write, HERE, HOME, attribution, history
import named
from closed import run as trial
from shipment import pack
from harbor_pack import inventory


def check(site, info, new, previous):
  key = info["scope"]
  src = new / "parts" / key
  old = previous / "parts" / key
  pre = load(old / "summary.json")
  now = load(src / "summary.json")
  require(
    all(pre[k] == now[k] for k in ("scope", "seal", "packet", "populations", "eligible")), "Raw input or grouping drift"
  )
  require(set(pre["index"]) <= set(now["index"]), "Lost exercise")
  for job in pre["index"]:
    a, b = [load(path / "jobs" / (job + ".json")) for path in (old, src)]
    require(a[1]["recipe"] == b[1]["recipe"] and a[3] == b[3], "Old task changed")
    require(
      {k: (v["status"], v["reward"], v["metrics"]) for k, v in a[4].items()}
      == {k: (v["status"], v["reward"], v["metrics"]) for k, v in b[4].items()},
      "Old rulings changed",
    )
  identity = load(src / "identity.json")
  if not identity["edits"]:
    require(pre["stats"] == now["stats"] and pre["schedule"] == now["schedule"], "Drift on an untouched dataset")
  if now["schedule"]["status"] == "pass":
    require(
      not info["issues"]
      and not info["disagreements"]
      and not info["countDifferences"]
      and info["counts"]["potential"] == info["counts"]["joined"] == now["schedule"]["jobs"],
      "Unconfirmed schedule",
    )
  return dict(
    scope=key,
    site=site,
    identity=identity,
    old=pre["schedule"],
    new=now["schedule"],
    new_labels=sorted(set(now["index"]) - set(pre["index"])),
    evidence=info,
    rejected=now["stats"]["roles_rejected"],
    eligible=now["eligible"],
    retained=len(pre["index"]),
  )


def assess(work, split, source, stage, prior):
  base = work / ("named-" + split)
  stamp = load(work / ("named-" + split + ".json"))["content"]
  require(stamp == load(work / ("named-repeat-" + split + ".json"))["content"], "Failed clean reproduction")
  new = named.trusted(work / split, base, stamp)
  old = dossier.trusted(work / source, stage["content"])
  require(load(old / "index.json") == load(new / "index.json"), "Unequal scope")
  report = load(work / ("letter-" + split + ".json"))
  require(
    report["engine"] == file_sha(HERE / "reconcile.mjs") and report["content"] == stamp and report["split"] == split,
    "Foreign check",
  )
  catalog = load(new / "catalog.json")
  require({v["scope"] for v in report["cases"].values()} == set(catalog["groups"]), "Missing site")
  results = {}
  extras = []
  for site, info in sorted(report["cases"].items()):
    row = check(site, info, new, old)
    results[site] = row
    folder = new / "parts" / row["scope"] / "jobs"
    for name in row["new_labels"]:
      job = load(folder / (name + ".json"))
      require(
        job[1]["source"]["seal"] == catalog["groups"][row["scope"]]["seal"] and job[2]["kind"] == "batch",
        "Unsupported change",
      )
      if attribution(job, prior, name) == name:
        extras.append(job)
  cases = []
  for lane in (new / "harbor").iterdir():
    cases.extend((lane / "tasks" / k, v) for k, v in load(lane / "qa.json")["results"].items())
  with ThreadPoolExecutor(max_workers=4) as pool:
    decisions = dict(pool.map(trial, cases))
  counts = sum((Counter(c) for c in decisions.values()), Counter())
  total = load(new / "summary.json")
  require(
    total["classes"] == len(decisions)
    and counts["pass"] == len(decisions)
    and sum(counts.values()) == 5 * len(decisions),
    "Missed controls",
  )
  expense = load(base / "timing.json")
  return dict(
    sites=results,
    prior=stage["content"],
    version=stamp,
    totals=total,
    expense=expense,
    closed=dict(entries=decisions, counts=dict(counts)),
    extra=[j[0] for j in extras],
  ), extras


def main(work, out):
  original = load(work / "measure.json")
  require(file_sha(work / "measure.json") == load(work / "model-pin.json")["measure"], "Original receipt changed")
  prior = history(work.parent)
  for split, folder in [("dev", "dev-01"), ("reserve", "first")]:
    root = dossier.trusted(work / folder, original["stages"][split]["content"])
    for f in sorted(root.glob("parts/*/jobs/*.json")):
      attribution(load(f), prior, "old/" + f.stem)
  before = len(prior[0].problems) + len(prior[1])
  require(before == original["stages"]["reserve"]["totals"]["cumulative"], "Logical coverage mismatch")
  rows = {}
  delta = []
  for split, folder in [("dev", "dev-01"), ("reserve", "first")]:
    rows[split], extras = assess(work, split, folder, original["stages"][split], prior)
    delta.extend(extras)
  methods = {
    p.name: file_sha(p)
    for p in (
      HERE / "refresh.py",
      HERE / "amendment.md",
      HERE / "reconcile.mjs",
      HOME / "test_connectors.py",
      HERE / "closed.py",
    )
  }
  require(not out.exists(), "Use a new directory")
  with TemporaryDirectory(dir=out.parent) as tmp:
    root = Path(tmp) / "complete"
    data = root / "harbor"
    data.mkdir(parents=True)
    info = dict(before=before, after=before + len(delta), engine=named.freeze(), methods=methods, stages=rows)
    if delta:
      n, _ = dossier.emit(data / "primary", delta, fingerprint(info), "primary")
      require(n == len(delta), "Lost task")
      info["delta"] = pack(data, root / "texsys-harbor-v8b.tar.gz")
      require(info["delta"]["fingerprint"] == fingerprint(inventory(data)), "Repack drift")
    write(root / "measure.json", info)
    root.rename(out)
  print(before, len(delta), info.get("delta"), file_sha(out / "measure.json"))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  main(a.work.resolve(), a.out.resolve())
