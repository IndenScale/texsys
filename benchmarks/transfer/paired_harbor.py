"""Run or audit one track without double-counting shared positive and negative controls."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import shutil

from campaign import invoke, images
from audit import controls, audit
from publish import fingerprint, inventory, load, put, require, file_digest, TRACKS


def validate(root, pin):
  require(fingerprint(inventory(root)) == pin, "Unexpected dataset")


def run(phase, dataset, work, track, pin, source, interface, workers):
  validate(dataset, pin)
  tier = dataset / track
  dest = work / track
  dest.mkdir(exist_ok=True, parents=True)
  if phase == "images":
    print(track, images(tier, dest, min(workers, 3)), flush=True)
  elif phase == "controls":
    names = load(dest / "images.json")
    check = load(tier / "qa.json")["results"]
    require(
      names.keys() == check.keys() and all(names[k]["image"] == v["image"] for k, v in check.items()), "Missing images"
    )
    for key in ("oracle", "nop"):
      invoke(tier, dest, key, workers)
  else:
    here = dest / interface if interface else dest
    trace = here / "trace"
    if phase == "replay":
      controls(tier, source)
      require(not here.exists(), "Use a fresh interface directory")
      here.mkdir()
      shutil.copytree(source, trace)
      require(fingerprint(inventory(trace)) == fingerprint(inventory(source)), "Wrong trace")
      controls(tier, trace)
      invoke(tier, here, "replay", workers)
    elif phase == "audit":
      result = audit(tier, trace, dest / "jobs/oracle", dest / "jobs/nop", here / "jobs/replay")
      result["interface"] = interface
      result["dataset"] = pin
      put(here / "receipt.json", result)
      print(track, interface, {k: v["counts"] for k, v in result["jobs"].items()}, file_digest(here / "receipt.json"))
    else:
      a, b = [load(dest / s / "receipt.json") for s in ("direct", "program")]
      for r in [a, b]:
        require(r["dataset"] == pin and r["tasks"] == len(load(tier / "qa.json")["results"]), "Dataset drift")
      require(
        a["contracts"] == b["contracts"]
        and a["model"] == b["model"]
        and file_digest(dest / "direct/trace/run.json") == load(dest / "program/trace/run.json")["control"],
        "Unpaired trials",
      )
      shared = {k: a["jobs"][k] for k in ["oracle", "nop"]}
      require(all(b["jobs"][k] == v for k, v in shared.items()), "Different control runs")
      jobs = dict(shared, direct=a["jobs"]["replay"], program=b["jobs"]["replay"])
      require(len(set(d["id"] for d in jobs.values())) == 4, "Duplicate trial identity")
      summary = dict(
        format="texsys.paired.harbor/1",
        track=track,
        classes=a["tasks"],
        trials=4 * a["tasks"],
        counts={k: v["counts"] for k, v in jobs.items()},
        rewards={k: v["rewards"] for k, v in jobs.items()},
        receipts={s: file_digest(dest / s / "receipt.json") for s in ("direct", "program")},
      )
      put(dest / "paired.json", summary)
      print(summary)
  validate(dataset, pin)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("phase", choices=["images", "controls", "replay", "audit", "aggregate"])
  p.add_argument("dataset", type=Path)
  p.add_argument("work", type=Path)
  p.add_argument("track", choices=TRACKS)
  p.add_argument("pin")
  p.add_argument("--source", type=Path)
  p.add_argument("--interface", choices=["direct", "program"])
  p.add_argument("--workers", type=int, choices=range(1, 6), default=2)
  x = p.parse_args()
  if x.phase == "replay" and not x.source or x.phase in ("replay", "audit") and not x.interface:
    p.error("Use --interface for replay and audit and --source for replay")
  run(x.phase, x.dataset.resolve(), x.work.resolve(), x.track, x.pin, x.source, x.interface, x.workers)
