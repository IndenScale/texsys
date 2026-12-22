"""Commit the external protocol and raw population before releasing the held-back measurements."""

from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
  str(HERE),
  str(HERE.parents[2] / "tools/environment_factory/recordings"),
  str(HERE.parent / "telemetry"),
]
import bank  # noqa: E402
from record_paths import source_batch, periodic, partition, local, check  # noqa: E402
from existing import population, REGISTRY  # noqa: E402
from ledger import fit, MODEL, seal, version, load  # noqa: E402
from enriched import engine  # noqa: E402

DEV = "sha256:e975762ec9571e3bf5df90d6d49e82d7917321db7c4b109a3e5faf5dc4947f50"
ENGINE = "sha256:3f74903f24be9a6b5fe91d138d82c48949937cd089c8ffae69ca7d974906c466"
GROWTH = "sha256:61307159830a3b0f232ff4501dc5d2b9699a766aa3b3e6baea7d3be7e9d7ac70"
RATES = "sha256:2d6913fd31a26c26a2794cd80b7357132053ebfdd148e4a5a93d9588174d9ae0"
BASE = "sha256:d1d59a2b5cdbc62eabb9b86fc2626d79495d3526147572c28da0c98a6c931ac7"
BEFORE = "sha256:a8dbcabbfe73a3a94fe2c2a6bbdd0d6cd9dc4a06dbc3c984f0bf453ccec771e2"


def inputs(home):
  check(
    seal(home / "before.json") == BASE
    and seal(home / "downloads.json") == "sha256:7a34654ca63b7b852462f0e4e998b7c32d3c8db7c7d71c1715183ea2e38895a9",
    "Older study changed",
  )
  report = load(home / "before.json")
  check(
    report["program"] == seal(HERE / "existing.py")
    and report["content"] == BEFORE
    and report["index"] == seal(home / "before-input/index.json")
    and report["receipt"] == seal(home / "prior/receipt.json"),
    "Wrong baseline",
  )
  snap = load(home / "before-input/index.json")
  check(snap["entries"] == population(home, "downloads"), "Source population differs")
  view = partition.verify(home / "originals/reserve", home / "before-input", snap)
  check(local.batches.identity(home / "prior/release") == BEFORE, "Changed previous release")
  return dict(source=REGISTRY, index=report["index"], release=BASE, partition=local.batches.identity(view))


def development(home):
  root = home / "dev-b"
  source = home.parent / "telemetry12/originals"
  source_batch.trusted(bank, root, DEV, source)
  check(
    version(source_batch.freeze(bank)) == ENGINE
    and seal(home / "growth.json") == GROWTH
    and seal(home / "rates-dev.json") == RATES,
    "Earlier study changed",
  )
  r = load(home / "rates-dev.json")
  check(
    r["pin"] == DEV
    and r["reference"] == seal(bank.HOME / "native_replay.py")
    and r["program"] == seal(HERE / "calibrate.py")
    and load(home / "growth.json")["program"] == seal(HERE / "growth.py"),
    "Calibration programs changed",
  )
  return root / "batch/release"


def probe():
  from datetime import datetime, timedelta
  from tempfile import TemporaryDirectory
  import openpyxl
  from io import BytesIO
  from zipfile import ZipFile, ZipInfo
  import re

  # Normalize creation timestamps in a small dual-run regression.
  with TemporaryDirectory() as temp:
    path = Path(temp) / "trial.xlsx"
    data = BytesIO()
    doc = openpyxl.Workbook()
    page = doc.active
    page.append(["Time", "Active power (W)", "Case_ID"])
    for i in range(24):
      page.append([datetime(2020, 1, 1) + timedelta(minutes=i * 15), 100, "A" if i < 12 else "B"])
    doc.save(data)
    with ZipFile(data) as z, ZipFile(path, "x") as out:
      for key in sorted(z.namelist()):
        raw = z.read(key)
        if key == "docProps/core.xml":
          raw = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", b"2020-01-01T00:00:00Z", raw)
        out.writestr(ZipInfo(key), raw)
    former, old = periodic.observe(path.read_bytes())
    now, found = bank.extract(path, dict(seal=seal(path)))
    check(
      len(former["scenarios"]) == 1 and not found and now["blockers"] == {"incomplete_measurements": 1},
      "Accidental session merge",
    )
    return dict(raw=seal(path), prior=old, prior_scenarios=len(former["scenarios"]), current=now)


def policy(home):
  files = [HERE / f for f in ("method.md", "registration.py", "existing.py", "calibrate.py", "growth.py")]
  files += [
    HERE.parent / f
    for f in (
      "telemetry/instrument.py",
      "telemetry/ledger.py",
      "program.py",
      "compute/Containerfile",
      "scored_runs.py",
      "intake/shipment.py",
    )
  ]
  files += [
    bank.HOME / "test_bank.py",
    bank.HOME / "native_replay.py",
    HERE.parent.parent / "engineering/evaluate_model.py",
  ]
  pins = {p.relative_to(local.ROOT).as_posix(): seal(p) for p in files}
  prior = inputs(home)
  root = development(home)
  return dict(
    format="texsys.recordings.freeze/1",
    source=prior,
    runner=engine(),
    model=MODEL,
    programs=pins,
    engine=ENGINE,
    dev=DEV,
    growth=GROWTH,
    rates=RATES,
    baseline=fit(root),
    control=probe(),
  )


def verify(home, pin):
  target = home / "freeze.json"
  check(seal(target) == pin and policy(home) == load(target), "Reproducibility failure")
  return load(target)


def main(home, pin, first):
  target = home / "freeze.json"
  if not pin:
    check(not first and not (home / "first").exists() and not target.exists(), "Existing seal")
    current = policy(home)
    check(version(probe()) == version(current["control"]), "Unstable control")
    local.write(target, current)
    print(seal(target), current["baseline"])
  else:
    verify(home, pin)
    if first:
      result = source_batch.build(bank, home / "originals/reserve", home / "first", ENGINE)
      verify(home, pin)
      print(result["content"], result)
      check(not result["decisions"].get("error"), "Unknown reader error")
    else:
      print(seal(target))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--expect")
  p.add_argument("--first", action="store_true")
  a = p.parse_args()
  main(a.work.resolve(), a.expect, a.first)
