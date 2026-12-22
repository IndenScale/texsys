"""Stratified portfolio insertions, measured with a trusted cache and full publication after every change."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from before import PANEL  # noqa:E402

sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/portfolio"))
from runtime import file_sha, load, write, fingerprint, check, partition  # noqa:E402
import factory  # noqa:E402

SALT = "texsys/portfolio/v18/insert-cost-1/"
COUNT = 2


def preselect(home, split):
  path = home / "panel/pool.json"
  check(file_sha(path) == PANEL, "Sample drift")
  rows = load(path)["records"]
  available = {k: v for k, v in rows.items() if v["split"] == split and v["members"]}
  selected = []
  for kind in sorted({v["kind"] for v in available.values()}):
    keys = [k for k, v in available.items() if v["kind"] == kind]
    selected.extend(sorted(keys, key=lambda k: fingerprint(SALT + k))[:COUNT])
  selected.sort(key=lambda k: fingerprint(SALT + "insert/" + k))
  return available, selected


def measure(home, run, label, pin, split):
  suite = home / "panel/raw" / split
  items, additions = preselect(home, split)
  registered = home / run
  proved = factory.trusted(registered, pin)
  check(set(items) == {p.name for p in suite.iterdir()}, "Material changed")
  cold = load(registered / "receipt.json")
  engine = cold["engine"]
  earlier = cold["tree"]["semantic"]
  target = home / label
  target.mkdir()
  write(
    target / "selected.json",
    dict(panel=PANEL, groups=additions, method=file_sha(Path(__file__)), salt=SALT, n=COUNT, reference=pin),
  )
  samples = []

  def add(k):
    digests = []
    for path in sorted((suite / k).rglob("*")):
      if path.is_file():
        relative = path.relative_to(suite)
        result = partition.stream(path, mutable / relative)
        digests.append(result["seal"])
    check(sorted(digests) == items[k]["members"], "Corrupt copy")

  totals = defaultdict(list)
  with TemporaryDirectory(dir=target) as tmp:
    stage = Path(tmp)
    mutable = stage / "raw"
    for k in sorted(items.keys() - set(additions)):
      add(k)
    prior = registered, pin
    last = None
    for i, key in enumerate([None] + additions):
      folder = stage / ("out-" + str(i))
      td = perf_counter()
      if key:
        add(key)
      copy_ms = factory.elapsed(td)
      start = perf_counter()
      info = factory.build(mutable, folder, engine, reuse=prior, workers=4)
      wall = factory.elapsed(start)
      raw = load(folder / "run/report.json", max_bytes=128 * 1024**2)
      summary = raw["summary"]
      check(not summary["admission"].get("error"), "Invalid task")
      changes = (
        {k: summary[k] - last[k] for k in ("groups", "with_tasks", "observed", "verified", "classes", "contracts")}
        if key
        else {}
      )
      direct = None
      if key:
        members = [v for v in raw["groups"].values() if v["source"] == key]
        check(len(members) == 1 and changes["groups"] == 1, "Different insertion set")
        direct = members[0]
        totals[items[key]["kind"]].append(wall)
      detail = dict(
        key=key,
        group=items[key]["kind"] if key else None,
        wall_ms=wall,
        copy_ms=copy_ms,
        elapsed_ms=info["elapsed_ms"],
        modes=info["modes"],
        receipt=info["receipt"],
        content=info["content"],
        delta=changes,
        status=direct["admission"] if direct else None,
        affected=sorted(direct["records"]) if direct else [],
        issues=direct["issues"] if direct else [],
      )
      write(
        target / f"snapshot-{i:02}.json",
        dict(
          detail=detail, metrics=load(folder / "metrics.json"), receipt=load(folder / "receipt.json"), summary=summary
        ),
      )
      last = summary
      samples.append(detail)
      prior = folder, info["receipt"]
      print(i, detail["group"], wall, changes, flush=True)
    check(
      earlier == samples[-1]["content"] and load(proved / "report.json", max_bytes=128 * 1024**2) == raw,
      "Cold result differs from sequence",
    )
  stamps = [v["wall_ms"] for v in samples[1:]]
  distribution = {k: dict(n=len(v), median_ms=median(v), low_ms=min(v), high_ms=max(v)) for k, v in totals.items()}
  summary = dict(
    format="texsys.portfolio.insertion/1",
    split=split,
    method=file_sha(Path(__file__)),
    reference=pin,
    salt=SALT,
    additions=additions,
    sequence=samples,
    authority={p.name: file_sha(p) for p in sorted(target.glob("*.json"))},
    status=dict(Counter(v["status"] for v in samples[1:])),
    median_ms=round(median(stamps), 4),
    min_ms=min(stamps),
    max_ms=max(stamps),
    by_kind=distribution,
    human_seconds=None,
    final=earlier,
  )
  dest = home / (label + ".json")
  write(dest, summary)
  print(file_sha(dest), summary["median_ms"], summary["status"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("split", choices=("dev", "reserve"))
  p.add_argument("run")
  p.add_argument("label")
  p.add_argument("--pin", required=True)
  a = p.parse_args()
  measure(a.home.resolve(), a.run, a.label, a.pin, a.split)
