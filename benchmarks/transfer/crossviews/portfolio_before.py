"""Submit unchanged original documents to the previously frozen mixed compiler."""

from __future__ import annotations

from argparse import ArgumentParser
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import atlas as panel  # noqa:E402
from atlas import check, save, file_sha, load  # noqa:E402

sys.path.insert(0, str(panel.ENGINE.parent / "portfolio"))
import factory  # noqa:E402
from runtime import freeze, fingerprint, partition  # noqa:E402

PANEL = "sha256:caf12d144b709bdf1e94a49215d8477b03c61d70f43380d1ef2124d86e671321"
ENTRY = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"
WIDTH = 128


def bound(work):
  path = work / "pool.json"
  check(file_sha(path) == PANEL, "Changed pool")
  doc = load(path)
  check(
    doc["sources"] == panel.PACKAGES
    and doc["protocol"] == file_sha(HERE / "protocol.md")
    and doc["method"] == file_sha(Path(panel.__file__)),
    "Changed enrollment",
  )
  check(fingerprint(freeze()) == ENTRY, "Changed portfolio")
  return doc


def collections(doc, step):
  chosen = sorted(k for k, v in doc["groups"].items() if v["split"] == step)
  check(len(chosen) == doc["summary"][step]["count"], "Missing group")
  return {step + f"-{i:03}": {k: doc["groups"][k] for k in values} for i, values in enumerate(batched(chosen, WIDTH))}


def files(doc, row):
  return [("via", row["layout"])] + [("qmk", p) for p in row["firmware"]]


def members(doc, subjects):
  entries = {}
  for key, row in subjects.items():
    for kind, path in files(doc, row):
      metadata = doc["members"][kind][path]
      check(metadata["split"] == row["split"], "Leaked document")
      name = key + "/p-" + metadata["token"][:24] + ".json"
      check(name not in entries, "Ambiguous name")
      entries[name] = dict(kind=kind, path=path, seal=metadata["raw"])
  return entries


def correct(folder, entries):
  current = partition.inventory(folder)["entries"]
  check({k: v["seal"] for k, v in current.items()} == {k: v["seal"] for k, v in entries.items()}, "Unbound originals")
  return current


def stage(folder, entries, bases):
  if not folder.exists():
    folder.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=folder.parent) as work:
      pending = Path(work) / "raw"
      for name, row in entries.items():
        dest = pending / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        src = bases[row["kind"]] / row["path"]
        check(partition.stream(src, dest)["seal"] == row["seal"], "File changed")
      correct(pending, entries)
      pending.rename(folder)
  return correct(folder, entries)


def verify(home, name, doc, subjects, params):
  actual = correct(home / "raw" / name, members(doc, subjects))
  check(fingerprint(actual) == params["members"], "Modified sources")
  dest = home / "earlier" / name
  info = load(dest / "receipt.json")
  check(info["engine"] == ENTRY and info["tree"]["semantic"] == params["content"], "Inconsistent result")
  run = factory.trusted(dest, params["receipt"])
  factory.derive.validate_source(home / "raw" / name, factory.aggregate.read(run / "plan.json"))
  groups = factory.aggregate.read(run / "report.json")["groups"]
  check(len(groups) == len(subjects), "Group loss")
  return run


def produce(home, step):
  doc = bound(home)
  roots = panel.intake.read_study()[1]
  bases = {k: home.parent / "corpus" / roots[k]["repo"].split("/")[-1] for k in panel.PACKAGES}
  items = {}
  metrics = {}
  for name, subjects in collections(doc, step).items():
    t = perf_counter()
    folder = home / "raw" / name
    entries = stage(folder, members(doc, subjects), bases)
    dest = home / "earlier" / name
    t1 = perf_counter()
    if not dest.exists():
      factory.build(folder, dest, ENTRY, workers=2)
    proof = file_sha(dest / "receipt.json")
    data = load(dest / "receipt.json")
    t2 = perf_counter()
    replay = factory.verify(folder, dest, proof, 2)
    params = items[name] = dict(
      receipt=proof,
      content=data["tree"]["semantic"],
      members=fingerprint(entries),
      originals=len(entries),
      size=len(subjects),
      repeat=replay["content"],
    )
    verify(home, name, doc, subjects, params)
    check(params["content"] == params["repeat"], "Cold equality failed")
    metrics[name] = dict(staging=t1 - t, first=t2 - t1, verify=perf_counter() - t2, human_seconds=None)
    print(name, len(entries), proof, flush=True)
  check(doc == bound(home), "Source registration changed")
  fn = home / "earlier" / (step + "-pins.json")
  seal = save(
    fn,
    dict(
      format="texsys.dual.initial/1",
      sources=PANEL,
      tool=ENTRY,
      method=file_sha(Path(__file__)),
      split=step,
      batches=items,
    ),
  )
  path = fn.with_name(step + "-times.json")
  if not path.exists():
    save(path, dict(receipt=seal, measurements=metrics))
  print(step, seal, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("step", choices=panel.SPLITS)
  a = p.parse_args()
  produce(a.home.resolve(), a.step)
