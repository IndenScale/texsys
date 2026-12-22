"""Measure the prior raw-file interface on every enrolled sample before interpreting the measurements."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from registry import locked, load, write, seal, check  # noqa: E402
import bank  # noqa: E402
from record_paths import source_batch, partition  # noqa: E402

POOL = "sha256:0fcb45fab63af1a673fe9605911e69f84983e48e67da73403fe56c649536351a"
OLD = "sha256:3f74903f24be9a6b5fe91d138d82c48949937cd089c8ffae69ca7d974906c466"


def corpus(home, acquisition):
  snap = locked(home, POOL)
  receipt = home / "downloads.json"
  check(seal(receipt) == acquisition, "Unknown capture")
  ledger = load(receipt)
  check(ledger["registry"] == POOL, "Changed capture")
  checked = {}
  for src in snap["catalogs"]:
    rows = ledger["measurements"][src]["files"]
    expect = {
      k: (key, r["fold"], v["bytes"])
      for key, r in snap["selected"].items()
      if r["provider"] == src
      for k, v in r["files"].items()
    }
    check({k: (v["group"], v["split"], v["bytes"]) for k, v in rows.items()} == expect, "Lost sample")
    for f, v in rows.items():
      check(f not in checked, "Repeated filename")
      checked[f] = v
  for fold in ("dev", "reserve"):
    material = partition.inventory(home / "originals" / fold)
    check(
      material["entries"]
      == {f: dict(bytes=r["bytes"], seal=r["seal"]) for f, r in checked.items() if r["split"] == fold},
      "Changed material",
    )
  check(len({v["seal"] for v in checked.values()}) == len(checked), "Unexpected duplicate")
  return snap, checked


def run(home, fold, pin):
  _, entries = corpus(home, pin)
  target = home / ("earlier-" + fold)
  view = home / "originals" / fold
  trial = source_batch.build(bank, view, target, OLD)
  source_batch.trusted(bank, target, trial["content"], view)
  check(trial["files"] == sum(v["split"] == fold for v in entries.values()), "Wrong denominator")
  receipt = home / ("earlier-" + fold + ".json")
  write(
    receipt,
    dict(
      format="texsys.earlier.study/1",
      registry=POOL,
      acquisition=pin,
      engine=OLD,
      program=seal(Path(__file__)),
      content=trial["content"],
      receipt=seal(target / "receipt.json"),
    ),
  )
  print(seal(receipt), flush=True)
  check(not trial["decisions"].get("error"), "Investigate reader exception")


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("pin")
  parser.add_argument("fold", choices=("dev", "reserve"))
  a = parser.parse_args()
  run(a.home.resolve(), a.fold, a.pin)
