"""KiCad data projections for any untrusted source board. Resource limits include both native exports."""

from __future__ import annotations
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "benchmarks/transfer/registration"))
import board_views as bridge  # noqa:E402
from board_views import check, file_sha, sign, read  # noqa:E402

TIMEOUT = 385
DEADLINE = 415


def identity():
  return dict(reader=bridge.method(), program=file_sha(Path(__file__)), container_s=TIMEOUT, client_s=DEADLINE)


def command(src, folder):
  args = bridge.command(src, folder)
  args[args.index("--timeout") + 1] = str(TIMEOUT)
  return args


def load(dest, key, method):
  report, row = bridge.validate(dest, key, method)
  check(
    report.get("csv") == (file_sha(dest / "positions.csv") if (dest / "positions.csv").exists() else None),
    "Position file changed",
  )
  check(report["exchange"] == exchange(row), "Export status mismatch")
  return report, row


def exchange(row):
  if row["status"] != "pass":
    return "not_available"
  if row.get("export", {}).get("code") == 124:
    return "timeout"
  if row.get("export", {}).get("code") != 0:
    return "export_failed"
  if row.get("ipc", {}).get("revision") != "C":
    return "unsupported_exchange"
  return "read"


def acquire(base, key, src, method):
  check(src.is_file() and not src.is_symlink() and file_sha(src) == key, "Different material")
  dest = base / key[7:]
  if dest.exists():
    return load(dest, key, method)
  t = monotonic()
  base.mkdir(exist_ok=True, parents=True)
  with TemporaryDirectory(dir=base) as d:
    stage = Path(d) / "out"
    stage.mkdir()
    path = stage / "layout.json"
    if src.stat().st_size > bridge.pcb.LIMIT:
      sign(path, dict(source=key, status="indeterminate", reason="file_limit"))
    else:
      with (stage / "native.log").open("xb") as log:
        result = subprocess.run(command(src, stage), stdout=log, stderr=subprocess.STDOUT, timeout=DEADLINE)
      check(
        result.returncode != 125 and b"ModuleNotFoundError" not in (stage / "native.log").read_bytes(),
        "Offline runtime unavailable",
      )
      if result.returncode:
        if path.exists():
          path.rename(stage / "interrupted.json")
        sign(path, dict(source=key, status="error", reason="native_worker", exit=result.returncode))
    check(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size < 36 * 1024**2, "Invalid adapter result")
    row = read(path)
    csv = stage / "positions.csv"
    report = dict(
      status=row["status"],
      source=key,
      reason=row.get("reason"),
      engine=method,
      record=file_sha(path),
      csv=file_sha(csv) if csv.is_file() else None,
      exchange=exchange(row),
      ms=round((monotonic() - t) * 1000, 5),
    )
    sign(stage / "observed.json", report)
    check(load(stage, key, method) == (report, row) and file_sha(src) == key, "Observation drift")
    stage.rename(dest)
  return report, row
