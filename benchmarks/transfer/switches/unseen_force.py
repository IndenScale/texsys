"""Publish repeatable group-level coverage and separate fresh decision sets from repeated measurements."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from series_report import analyze, view, packets, check, load, write, seal  # noqa: E402
from freeze_force import ACQUIRED, confirm  # noqa: E402
from portable import FROZEN  # noqa: E402

SEAL = "sha256:562c53be21cc2dfd83017947a45c8cc06c66873d49550903afd21ec998aa0b40"
FULL = "sha256:a3562ee948a54399ec361ace7cc094f0c5f93c5a049356418678a6e31b7316f7"
REFERENCE = "sha256:ddcaae837f5fc958352525ec939cc9afe7ad94135e2ee25a7a916f992703fffe"


def experiment(home):
  policy = confirm(home, FROZEN)
  first = home / "blind.json"
  check(seal(first) == SEAL and load(first)["policy"] == FROZEN, "Different first attempt")
  groups = load(first)["runs"]
  check(seal(home / "lineage-dev.json") == REFERENCE, "Reference drift")
  check(groups.keys() == policy["development"].keys() == {"single", "joint"}, "Different engineering scope")
  return policy, groups


def populations(home, policy, runs):
  found = set()
  features = {}
  for split, entries in (("dev", policy["development"]), ("reserve", runs)):
    for kind, (label, pin) in entries.items():
      _, rec, base = view(home, split, kind, label, pin)
      items = packets(base)
      classes = {
        row["form"] for entry in rec["sources"].values() for row in entry["objects"] if row["admission"] == "pass"
      }
      check(len(items) == len(classes) == rec["classes"], "Class drift")
      features[label] = dict(
        split=split,
        configuration=kind,
        forms=sorted(classes),
        new=len(classes - found),
        repeated=sorted(classes & found),
      )
      found.update(classes)
  return features


def main(home):
  path = home / "lineage-reserve.json"
  check(not path.exists(), "New result required")
  policy, runs = experiment(home)
  cert = dict(capture=ACQUIRED, file="full-reserve", seal=FULL)
  report = analyze(home, "reserve", runs, cert)
  classes = populations(home, policy, runs)
  report.update(registration=FROZEN, first=SEAL, reference=REFERENCE, version=seal(Path(__file__)), overlap=classes)
  write(path, report)
  print(
    report["totals"], report["comparisons"], [(k, len(v["forms"]), v["new"]) for k, v in classes.items()], seal(path)
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  main(p.parse_args().work.resolve())
