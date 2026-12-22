"""Reissue one externally approved group. Both content pins must come from the evaluator."""

from argparse import ArgumentParser
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import selective as adapter  # noqa:E402
from selective import traced, lib, check, file_sha, fingerprint  # noqa:E402


def verified(path, pin, source):
  check(path.is_file() and not path.is_symlink() and file_sha(path) == pin, "Unknown enrollment")
  doc = lib.load(path, max_bytes=128 * 1024**2)
  entry = doc["group"]
  check(entry["entries"], "No approved group")
  units, index = lib.batches.discover(source)
  selected = {}
  for k in entry["entries"]:
    name = fingerprint(k)[7:39]
    r = index["entries"].get(name)
    check(r and r["subject"] == entry["entries"][k]["subject"] and not r["auxiliary"], "Unbound observation")
    selected[k] = r["seal"]
  check(
    len(units) == len(selected) == index["files"] and fingerprint(selected) == entry["selection"], "Wrong population"
  )
  return entry, frozenset(selected.values())


def study(engine):
  sys.path[:0] = [str(HERE.parent / d) for d in ("linkage", "observations", "plant")]
  import panel_study
  import plant_study
  import dualfeed_study
  import primary_study

  for model in (panel_study, plant_study, dualfeed_study, primary_study):
    if traced.policy(traced.Driver(model, [])) == engine:
      return model
  raise ValueError("No installed evaluator matches the approved engine")


def reissue(reference, pin, source, destination, previous, producer):
  entry, admitted = verified(reference, pin, source)
  model = study(entry["engine"])
  driver = traced.Driver(model, admitted)
  check(file_sha(reference) == pin, "Enrollment changed")
  return adapter.build(driver, source, destination, entry["engine"], producer, previous, expected=entry["release"])


def main():
  p = ArgumentParser(description=__doc__)
  subs = p.add_subparsers(dest="action", required=True)
  subs.add_parser("version")
  cmd = subs.add_parser("build")
  cmd.add_argument("reference", type=Path)
  cmd.add_argument("pin")
  cmd.add_argument("source", type=Path)
  cmd.add_argument("destination", type=Path)
  cmd.add_argument("--producer", required=True)
  cmd.add_argument("--prior", nargs=2, metavar=("BATCH", "PIN"))
  a = p.parse_args()
  if a.action == "version":
    print(adapter.producer())
    return
  previous = (Path(a.prior[0]), a.prior[1]) if a.prior else None
  record = reissue(a.reference, a.pin, a.source, a.destination, previous, a.producer)
  print(json.dumps(record, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
  main()
