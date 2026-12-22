"""Replay just the earliest submitted working source, unchanged and without model contact."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from freeze_force import confirm, check, seal, write, load, view, rig, lib  # noqa: E402
from series_report import packets  # noqa: E402
import program  # noqa: E402
from scored_runs import tagged  # noqa: E402

FROZEN = "sha256:0abb25db7918ad4e4cf014c10044f397abfed10c86a1b02f3e3e906bd580cc1c"
CONTROL = "sha256:c51d46748adb8920b355350197354c6c3864b4a2ae5d19031a47bdab6aa951c7"
SOURCE = "sha256:e0d0012fa36179a4200200a8bed2939edc81948bcde5bf71d5296593e12606ea"
TRIAL = "sha256:58ba3ad073318c484010735c7a408b8776b86ce41f2ce82775eda262b69ef07c"


def control(home):
  check(seal(HERE / "portability.md") == TRIAL, "Experiment changed")
  base = home / "agent/dev-code"
  prior = base / "run.json"
  check(seal(prior) == CONTROL, "Different parent run")
  data = load(prior)
  origin = min(data["results"], key=lambda x: x["task"])
  index = origin["submission"]
  source = load(base / origin["task"] / str(index) / "program.json")["code"]
  check(lib.digest(source.encode()) == SOURCE == origin["actions"][index - 1]["source"], "Wrong program")
  img = program.runtime()
  check(img == data["image"], "Changed execution sandbox")
  return source, origin["task"], img


def replay(home, pin, dst):
  check(not dst.exists(), "Existing result")
  rules = confirm(home, FROZEN)
  check(seal(home / "blind.json") == pin, "Unregistered release")
  trial = load(home / "blind.json")
  check(trial["policy"] == FROZEN, "Unregistered protocol")
  source, item, image = control(home)
  result = {}
  for part, groups in [("dev", rules["development"]), ("reserve", trial["runs"])]:
    for which, (label, signature) in groups.items():
      _, _, root = view(home, part, which, label, signature)
      records = packets(root)
      report = {}
      for key, o in sorted(records.items()):
        if part == "dev" and which == "single" and key == item:
          continue
        record = load(root / "harbor/primary/tasks" / key / "environment/public/record.json")
        check(record == o["record"], "Public packet changed")
        start = perf_counter()
        error = None
        try:
          _, choice = program.sandbox(source, record, image)
        except ValueError as e:
          error = str(e)[:120]
          choice = None
        elapsed = round(1000 * (perf_counter() - start), 3)
        hard, effort = rig.judge(o["profile"], o["certificate"], choice)
        report[key] = dict(
          choice=choice, record=lib.fingerprint(record), error=error, elapsed_ms=elapsed, **tagged(hard, effort)
        )
      metrics = dict(
        count=len(report),
        passed=sum(x["rewards"]["reward"] for x in report.values()),
        optimal=sum(x["rewards"]["at_bound"] for x in report.values()),
        errors=sum(x["error"] is not None for x in report.values()),
      )
      result[label] = dict(actions=report, measurements=metrics, parent=signature)
      print(label, metrics, flush=True)
  check(
    (source, item, image) == control(home) and rules == confirm(home, FROZEN) and seal(home / "blind.json") == pin,
    "Evidence drift",
  )
  write(
    dst,
    dict(
      format="texsys.switch.transfer-program/1",
      study=TRIAL,
      code=SOURCE,
      program=seal(Path(__file__)),
      runtime=image,
      origin=item,
      control=CONTROL,
      blind=pin,
      groups=result,
    ),
  )
  print(seal(dst))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("pin")
  a = p.parse_args()
  replay(a.home.resolve(), a.pin, a.home.resolve() / "fixed-source.json")
