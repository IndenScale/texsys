"""Insertion and deletion order for existing signed engineering cohorts."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import sys
import shutil

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2] / "tools/environment_factory/incremental"
sys.path[:0] = [str(HERE), str(ENGINE)]
import domains as domain  # noqa:E402
from domains import check, load, write, fingerprint, grouped, file_sha  # noqa:E402

SALT = "texsys/cost/24/"
PINS = {
  "fixture-first": "77f4bb50e4226f5d75443b09e7f3c7abef336516162d71eed782404add5d9268",
  "fixture-second": "7c004cfc158751761dfdc081cb68545cdc5350ea4d520613d0df689b8d1d707e",
  "meter-first": "d300f1e839bdb76de12f37dd2c7e978b5c8bb4bb8db64a217158e7bcbc792702",
  "meter-second": "7c6a7904b45d9f5f4c5f8148f21b0805b1c07a15464b4c2ee22e4f268b342686",
  "meter-archived": "0f5c273239587d85bae7aef68febbde152e2d0fcdd189b493209bde21adf922b",
  "cable-dev": "bb3dcdedbd7211e1cb105f425e0488c64aed3e59e64900b8e4c3073685500c18",
  "cable-first": "d3bc48ab705a5d9b33b43e5daedec73addf8546dcefade49a38ab62f6070a39a",
  "cable-second": "a4912de75f60c1ed5a899e3d03aec58b2a70a06f11f2598c0e16cff0ea90da1b",
}
DEVELOPMENT = ("fixture-first", "meter-first", "cable-dev")


def save(target, doc):
  if not target.exists():
    write(target, doc)
  check(fingerprint(load(target, max_bytes=128 << 20)) == fingerprint(doc), "Conflicting receipt")
  return file_sha(target)


def load_panel(work, key):
  kind, phase = key.split("-")
  path = work.parent / {"fixture": "views21", "meter": "channels22", "cable": "racks23"}[kind]
  receipt = (
    path
    / {
      "fixture": phase + "-insertions.json",
      "meter": phase + "-observed/compiled/study.json",
      "cable": "joint-cost-" + phase + ".json",
    }[kind]
  )
  check(file_sha(receipt) == "sha256:" + PINS[key], "Changed study")
  study = load(receipt, max_bytes=128 << 20)
  driver = domain.registered(path, kind, phase)
  if kind == "fixture":
    dirs = sorted((path / "raw").glob(phase + "-*"))
    order = [r["label"] for r in study["steps"] if r["label"]]
    original = {r["label"]: r["receipt"] for r in study["steps"]}
  elif kind == "meter":
    release = max(sorted(study["releases"]), key=lambda k: len(study["releases"][k]["groups"]))
    dirs = [path / (phase + "-observed/inputs") / release]
    order = sorted((p.name for p in dirs[0].iterdir()), key=lambda k: sha256((SALT + k).encode()).digest())[:12]
    original = {order[-1]: study["releases"][release]["content"]}
  else:
    dirs = [path / "raw" / phase]
    order = [r["book"] for r in study["rows"]]
    original = {r["book"]: r["receipt"] for r in study["rows"]}
  choices = {p.name: p for root in dirs for p in root.iterdir()}
  check(
    len(choices) == sum(len(list(root.iterdir())) for root in dirs)
    and choices.keys() >= set(order)
    and len(set(order)) == len(order),
    "Source collision",
  )
  return driver, choices, order, original


def register(work):
  rows = {}
  for key in PINS:
    driver, places, order, prior = load_panel(work, key)
    snapshots = {n: grouped.partition.inventory(p)["entries"] for n, p in places.items()}
    rows[key] = dict(
      driver=driver.pin,
      source=PINS[key],
      pool=fingerprint(snapshots),
      already=prior.get(order[-1]),
      arrivals=order,
      count=len(places),
      files=sum(len(v) for v in snapshots.values()),
      bytes=sum(m["bytes"] for d in snapshots.values() for m in d.values()),
      split="dev" if key in DEVELOPMENT else "transfer",
    )
  return dict(
    format="texsys.cost.panels/1",
    salt=SALT,
    panels=rows,
    proposal=file_sha(HERE / "protocol.md"),
    entry=file_sha(Path(__file__)),
    registry=file_sha(Path(domain.__file__)),
  )


def seal(work, key, stamp):
  index = work / "panels.json"
  check(file_sha(index) == stamp, "Missing input receipt")
  doc = load(index)
  driver, places, order, prior = load_panel(work, key)
  row = doc["panels"][key]
  check(
    doc["proposal"] == file_sha(HERE / "protocol.md")
    and doc["entry"] == file_sha(Path(__file__))
    and doc["registry"] == file_sha(Path(domain.__file__)),
    "Policy changed",
  )
  check(driver.pin == row["driver"] and row["arrivals"] == order and row["source"] == PINS[key], "Sampling changed")
  check(
    fingerprint({n: grouped.partition.inventory(p)["entries"] for n, p in places.items()}) == row["pool"],
    "Different original bytes",
  )
  return driver, places, order, prior


def size(path):
  return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def baseline(driver, raw, out, previous):
  start = perf_counter()
  before = driver.check(raw)
  item = grouped.build(driver.driver, raw, out, driver.pin, previous)
  check(before == driver.check(raw), "Inputs changed")
  built = perf_counter()
  driver.verify(raw, out, item["content"])
  end = perf_counter()
  h = out / "batch/timing.json"
  return dict(
    receipt=item["content"],
    cached=item["cached"],
    tasks=item["tasks"],
    classes=item["classes"],
    counts=item["decisions"],
    build_ms=1000 * (built - start),
    verify_ms=1000 * (end - built),
    ready_ms=1000 * (end - start),
    full_ms=1000 * (end - start),
    bytes=size(out),
    pack_ms=load(h)["harbor_ms"] if h.exists() else 0,
  )


def setup(root, places, order):
  src = root / "raw"
  src.mkdir()
  for name in sorted(places.keys() - set(order)):
    shutil.copytree(places[name], src / name)
  return src


def reference(work, key, stamp):
  driver, places, order, prior = seal(work, key, stamp)
  rows = []
  previous = None
  with TemporaryDirectory(dir=work) as tmp:
    space = Path(tmp)
    src = setup(space, places, order)
    for i, label in enumerate(([None] if len(places) > len(order) else []) + order):
      start = perf_counter()
      if label:
        shutil.copytree(places[label], src / label)
      copy = 1000 * (perf_counter() - start)
      out = space / str(i)
      result = baseline(driver, src, out, previous)
      check(
        (label not in prior or prior[label] == result["receipt"])
        and result["cached"] == (len(list(src.iterdir())) - 1 if previous else 0),
        "Previous release diverged",
      )
      previous = (out, result["receipt"])
      state = load(out / "projection/report.json")["sources"]
      check(not result["counts"].get("error"), "Operational error")
      item = dict(label=label, copy_ms=copy, status=state[grouped.name(label)]["status"] if label else None, **result)
      rows.append(item)
      print(key, len(rows), item["classes"], round(item["full_ms"], 1), flush=True)
    cold = baseline(driver, src, space / "cold", None)
    check(cold["receipt"] == rows[-1]["receipt"], "Cold re-build changed")
  seal(work, key, stamp)
  stats = [v for v in rows if v["label"]]
  metric = median(v["full_ms"] + v["copy_ms"] for v in stats)
  doc = dict(
    format="texsys.cost.baseline/1",
    key=key,
    panels=stamp,
    cold=cold,
    rows=rows,
    median_ms=metric,
    status=dict(Counter(v["status"] for v in stats)),
    human_seconds=None,
  )
  print(save(work / "old" / (key + ".json"), doc), metric, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("target", choices=["enroll", *PINS])
  p.add_argument("--seal")
  a = p.parse_args()
  work = a.home.resolve()
  if a.target == "enroll":
    doc = register(work)
    print(save(work / "panels.json", doc), [(k, v["count"], v["files"]) for k, v in doc["panels"].items()])
  else:
    reference(work, a.target, a.seal)
