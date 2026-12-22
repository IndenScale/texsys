"""Run the intact portfolio entry point over each release without disclosing any held-out decisions."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(ROOT / "tools/environment_factory/portfolio")]
import source as src  # noqa:E402
from source import check, load, save, file_sha  # noqa:E402
import factory  # noqa:E402
from runtime import partition, freeze, fingerprint  # noqa:E402

PANEL = "sha256:8b98aae989fca268a8952c7d888f46caee232c12134fe2fc3b0cf47dc7cac49e"
ENTRY = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"


def bound(home):
  registry = home / "selection.json"
  check(file_sha(registry) == PANEL and src.inputs(home) == load(registry, max_bytes=64 * 1024**2), "Cohort changed")
  check(fingerprint(freeze()) == ENTRY, "Different infrastructure")
  return src.inputs(home)["batches"]


def materials(home, k, meta):
  raw = home / "inputs" / k
  index = home / "receipts" / (k + ".json")
  manifest = load(index)
  check(load(home / "cost" / (k + ".json"))["receipt"] == file_sha(index), "Wrong material receipt")
  check(
    meta["system_count"] == manifest["systems"] and len(meta["subjects"]) == manifest["scopes"], "Wrong release counts"
  )
  if meta["subjects"]:
    check(
      partition.inventory(raw)["entries"] == manifest["manifest"]
      and {p.name for p in raw.iterdir()} == meta["subjects"].keys(),
      "Source bytes have changed",
    )
  else:
    check(not manifest["manifest"], "Unexpected file")
  return raw


def produce(home, step, dest):
  groups = bound(home)
  records = {}
  dest.mkdir(exist_ok=True)
  start = perf_counter()
  for code, group in sorted(groups.items()):
    if group["split"] != step:
      continue
    entry = home / "receipts" / (code + ".json")
    raw = materials(home, code, group)
    value = dict(split=step, manifest=file_sha(entry), receipt=None)
    if group["subjects"]:
      target = dest / code
      receipt = dest / (code + ".json")
      if not target.exists():
        result = factory.build(raw, target, ENTRY, workers=3)
        save(receipt, result)
      info = load(receipt)
      check(info["engine"] == ENTRY and not info["product_release"], "Offline package drift")
      run = factory.trusted(target, info["receipt"])
      factory.derive.validate_source(raw, factory.aggregate.read(run / "plan.json"))
      check(len(factory.aggregate.read(run / "report.json")["groups"]) == len(group["subjects"]), "Partial cohort")
      value.update(receipt=info["receipt"], result=file_sha(receipt))
    print(code, value["receipt"], flush=True)
    records[code] = value
  check(bound(home) == groups, "Inputs changed")
  stamp = save(
    dest / (step + "-pins.json"),
    dict(format="texsys.power.earlier/1", roster=PANEL, records=records, tool=ENTRY, method=file_sha(Path(__file__))),
  )
  print(step, stamp, round(perf_counter() - start, 3))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["dev", "first", "second"])
  a = p.parse_args()
  root = a.home.resolve()
  produce(root, a.phase, root / "earlier")
