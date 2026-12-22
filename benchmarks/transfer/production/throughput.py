"""Measure incremental ingestion against immutable cold releases, including unsuccessful source groups."""

from __future__ import annotations
from argparse import ArgumentParser
from contextlib import contextmanager
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/catalogue"))
import segments as seg  # noqa: E402
from catalog_paths import DRIVERS, raw, lib, identity, partition, source, check  # noqa: E402

ENGINE = {
  "cycle": "sha256:04fb87b39dce088b22da44c980de2f908ad75322d296632bce4822f868ae5ee2",
  "duty": "sha256:d6051f25e2e572afa3c98b18ae6f137f065ca2de07e2c8438c555da68ff1d9da",
  "meter": "sha256:b9eddd0e452710e921140018595d56f3494fac136d98704e62a2feee4d7f312b",
}
COLD = {
  ("meter", "dev"): ("signals13/dev-b", "sha256:e975762ec9571e3bf5df90d6d49e82d7917321db7c4b109a3e5faf5dc4947f50"),
  ("meter", "reserve"): ("signals13/first", "sha256:57dd20e90426baebeebbcd1ad5fbfa7ab5a8c172d10b1b38f3cedef88de14ea0"),
  ("cycle", "dev"): ("keys14/dev-a", "sha256:18f41f27f9ce76baf96a030201502a62cece16bf063a93b1f8aa233a459c7cb6"),
  ("cycle", "reserve"): ("keys14/first", "sha256:5f15f21a4eba574749582af7fabc0a3044a4bb1e57404f99e2f9b7b923023b24"),
  ("duty", "dev"): ("keys14/joint-a", "sha256:f4a26c526915fc6b2995791cbdefaaf3e88e5d78809c655ae4356e017cd25092"),
  ("duty", "reserve"): (
    "keys14/joint-first",
    "sha256:fda0a2130b958bb85a59d10d2974cac369fdf8ca229512fe4bb6dc66b28cff78",
  ),
}
POWER_ORDER = "sha256:61307159830a3b0f232ff4501dc5d2b9699a766aa3b3e6baea7d3be7e9d7ac70"
load = lib.load
seal = lib.file_sha


def plan(parent, kind, fold):
  if kind != "meter":
    material = parent / "keys14/sets" / fold
    original = material if kind == "duty" else parent / "keys14/originals" / fold
    return original, {a.name: a for a in sorted(material.iterdir())}
  if fold == "reserve":
    root = parent / "signals13/originals/reserve"
    return root, {x.name: [x.name] for x in sorted(root.iterdir())}
  path = parent / "signals13/growth.json"
  check(seal(path) == POWER_ORDER, "Changed power source order")
  record = load(path)
  return parent / "telemetry12/originals", {label: record["groups"][label]["members"] for label in record["order"]}


@contextmanager
def subset(kind, root, key, value, meta, home):
  if kind == "duty":
    with source(kind, root, key) as stage:
      yield stage
  elif kind == "cycle":
    yield DRIVERS[kind], value
  else:
    with TemporaryDirectory(dir=home) as temp:
      folder = Path(temp)
      for rel, entry in meta.items():
        if any(rel == s or rel.startswith(s + "/") for s in value):
          check(partition.stream(root / rel, folder / rel) == entry, "Changed original")
      yield DRIVERS[kind], folder


def distribution(times):
  values = sorted(times)
  return dict(
    median=round(median(values), 4),
    p90=values[ceil(len(values) * 0.9) - 1],
    maximum=max(values),
    total=round(sum(values), 4),
    last=times[-1],
  )


def compare(baseline, prior, folder, matched, tested):
  report = load(folder / "projection/report.json")
  check(not matched.intersection(report["sources"]), "Revisited a source")
  observations = 0
  for rel, row in report["sources"].items():
    check(row == prior["sources"][rel], "Changed file judgement, objects or evidence")
    matched.add(rel)
    paths = [Path("projection/sources") / (raw.key(rel) + ".json")]
    for obj in row["objects"]:
      observations += 1
      paths.append(Path("projection/data") / obj["file"])
      if obj["admission"] == "pass":
        paths.append(Path("batch/release/parts") / obj["subject"] / "packet.json")
        tested.add(obj["task"])
    for path in paths:
      check(seal(baseline / path) == seal(folder / path), "Changed projection or task mechanics")
  return observations


def run(home, kind, fold):
  check(seg.fingerprint_of(DRIVERS[kind]) == ENGINE[kind], "Changed implementation")
  dest = home / (kind + "-" + fold)
  check(not dest.exists(), "Use a new output")
  dest.mkdir()
  ref, old_pin = COLD[kind, fold]
  old = home.parent / ref
  original, pieces = plan(home.parent, kind, fold)
  meta = partition.inventory(original)["entries"]
  with source(kind, original) as (adapter, staged):
    initial = raw.trusted(adapter, old, old_pin, staged)
    baseline = load(initial / "report.json")
  start = perf_counter()
  store = dest / "library"
  pin = seg.start(DRIVERS[kind], store)
  initialized = seg.elapsed(start)
  matched = set()
  tested = set()
  compared = 0
  steps = {}
  for label, items in pieces.items():
    start = perf_counter()
    with subset(kind, original, label, items, meta, home) as (driver, src):
      prepare = seg.elapsed(start)
      result = seg.add(driver, src, store, pin, label)
      added = seg.elapsed(start)
    wall = seg.elapsed(start)
    check(
      result["validated_scope"] == "incoming" and not result["reused"] and result["previous"] == pin,
      "Incorrect admission",
    )
    pin = result["content"]
    folder = store / "pieces" / seg.code(result["unit"])
    compared += compare(old, baseline, folder, matched, tested)
    c = result["counts"]
    check(c["documents"] == len(matched) and c["tasks"] == len(tested), "Missing or duplicate task")
    steps[label] = dict(**result, prepare_ms=prepare, finish_ms=round(wall - added, 4), wall_ms=wall)
    print(label, c["classes"], wall, flush=True)
  check(matched == set(baseline["sources"]) and compared == baseline["projections"], "Source omissions")
  start = perf_counter()
  published = dest / "published"
  with source(kind, original) as (adapter, staged):
    report = seg.assemble(adapter, staged, store, pin, published)
  publish_ms = seg.elapsed(start)
  check(
    report["counts"] == c
    and c["documents"] == baseline["files"]
    and all(c[k] == baseline[k] for k in ["tasks", "decisions", "classes"]),
    "Divergent final counts",
  )
  delivery = load(old / "batch/release/summary.json")["delivery"] if (old / "batch").exists() else None
  check(delivery == report["delivery"], "Harbor content diverged")
  if delivery:
    check(
      identity(old / "batch/release/harbor/primary") == identity(published / "harbor/primary") == delivery["content"],
      "Harbor package mismatch",
    )
  else:
    check(not (published / "harbor").exists(), "Spurious release")
  with source(kind, original) as (adapter, staged):
    raw.trusted(adapter, old, old_pin, staged)
  wall = distribution([s["wall_ms"] for s in steps.values()])
  return dict(
    format="texsys.production.measurement/1",
    kind=kind,
    partition=fold,
    program=seal(Path(__file__)),
    protocol=seal(HERE / "protocol.md"),
    engine=ENGINE[kind],
    baseline=old_pin,
    cold_ms=load(old / "timing.json")["total_ms"],
    documents=len(meta),
    bytes=sum(x["bytes"] for x in meta.values()),
    projections=compared,
    tasks=len(tested),
    order=list(pieces),
    steps=steps,
    start_ms=initialized,
    add_ms=wall,
    release=report,
    publish_ms=publish_ms,
    total_ms=round(initialized + wall["total"] + publish_ms, 4),
    human_time_s=None,
    product_gain=0,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("kind", choices=DRIVERS)
  p.add_argument("fold", choices=("dev", "reserve"))
  a = p.parse_args()
  home = a.home.resolve()
  receipt = home / (a.kind + "-" + a.fold + ".json")
  check(not receipt.exists(), "Do not overwrite measurements")
  record = run(home, a.kind, a.fold)
  lib.write(receipt, record)
  print(seal(receipt), record["add_ms"], record["publish_ms"], record["total_ms"], record["release"]["counts"])
