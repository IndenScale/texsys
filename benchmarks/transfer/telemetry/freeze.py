"""Seal the first external measurements before reading held-out engineering values."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ledger import before, local, load, check, release, snapshot, fit, PARTS, RUNS, MODEL, seal, current, version  # noqa: E402
from enriched import engine  # noqa: E402
from audit import controls  # noqa: E402

PROGRAMS = (
  "capture.py",
  "before.py",
  "protocol.md",
  "method.md",
  "instrument.py",
  "ledger.py",
  "sweep.py",
  "intervene.py",
  "freeze.py",
)
SWEEP = "sha256:a75c21f0339dbcf55a50da64431e82622be58da20dd127f13675e9d1316af867"
ATTACK = "sha256:6e550246fc737bc2d4af1f059a07809ab2fdca21f793162c181f4f87871f853e"


def programs():
  names = [HERE / f for f in PROGRAMS]
  names.extend([current.HOME / "test_periodic.py", current.HOME.parent / "delivery/partition.py"])
  names.extend(
    HERE.parent / f
    for f in (
      "scored_runs.py",
      "program.py",
      "compute/Containerfile",
      "intake/shipment.py",
      "../engineering/evaluate_model.py",
    )
  )
  return {p.resolve().relative_to(local.ROOT).as_posix(): seal(p) for p in names}


def experiment(work):
  snapshot(work, "dev")
  check(
    seal(work / "input-dev/index.json") == "sha256:1bb709839874541ccddfdf9e9c31a3a535863b5b747cd736e01bbabaab4f95ae",
    "Changed import",
  )
  for k, v in PARTS.items():
    check(seal(work / ("prior-" + k + ".json")) == v, "Unsealed phase")
  check(
    seal(work / "sweep-dev.json") == SWEEP and seal(work / "interventions-dev.json") == ATTACK,
    "Changed calibration records",
  )
  check(
    load(work / "sweep-dev.json")["engine"] == seal(HERE / "sweep.py")
    and load(work / "interventions-dev.json")["program"] == seal(HERE / "intervene.py"),
    "Changed probes",
  )
  series = {}
  for key, (driver, name, pin, compiler) in RUNS.items():
    root = release(work, key)
    transcripts = {}
    for mode in ("direct", "code"):
      folder = work / "agent" / (key + "-" + mode)
      _, run, _ = controls(root / "harbor/primary", folder)
      check(
        run["model"] == MODEL["id"] and all(MODEL[q] == run[q] for q in ("temperature", "max_turns", "max_tokens")),
        "Changed agent conditions",
      )
      transcripts[mode] = seal(folder / "run.json")
    series[key] = dict(compiler=compiler, folder=name, pin=pin, controls=fit(root), traces=transcripts)
  check(series["dev"]["controls"] == series["exact"]["controls"], "Unexpected decision changes in development group")
  return dict(
    format="texsys.meter.protocol/1",
    source=before.POOL,
    prior=PARTS,
    acquisition=seal(work / "downloads.json"),
    runner=engine(),
    programs=programs(),
    model=MODEL,
    phases=series,
    sweep=SWEEP,
    probes=ATTACK,
  )


def trusted(work, pin):
  path = work / "freeze.json"
  check(seal(path) == pin and load(path) == experiment(work), "Changed study assumptions")
  return load(path)


def first(work, pin, split, name):
  doc = trusted(work, pin)
  check(split in ("reserve", "superseded") and name.isidentifier(), "Expected an external group")
  folder = work / name
  check(not folder.exists(), "Keep earlier evaluations")
  view, snap = snapshot(work, split, not (work / ("input-" + split)).exists())
  check(snap["ready"], "All materials exceed policy")
  run = local.batches.build(current, view, folder, doc["phases"]["exact"]["compiler"])
  snapshot(work, split)
  trusted(work, pin)
  result = seal(folder / "receipt.json")
  print(split, run["content"], result, run["admission"], run["classes"], run["blockers"], len(snap["held"]), flush=True)
  check(not run["admission"].get("error"), "Unexpected scanner error")


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--expect")
  p.add_argument("--apply", choices=["reserve", "superseded"])
  p.add_argument("--name")
  a = p.parse_args()
  base = a.work.resolve()
  path = base / "freeze.json"
  if a.apply:
    if not a.expect or not a.name:
      p.error("Expected an immutable manifest and new output")
    first(base, a.expect, a.apply, a.name)
  elif a.expect:
    trusted(base, a.expect)
    print(seal(path))
  else:
    check(not any(t.exists() for t in (path, base / "input-reserve", base / "input-superseded")), "Existing evaluation")
    record = experiment(base)
    local.write(path, record)
    print(seal(path), version(record))
