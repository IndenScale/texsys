"""Rebuild a private, reproducible archive of metering source bytes from the fixed acquisition receipts."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import shutil
import os

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from additional import ps, save, read, check, seal  # noqa:E402

EXTRAS = {
  "power20/extra-first/companions.json": ("3eadc538c9285615cd11f28a1f034ade76e144b153a30865018e978d497fed84", "inputs"),
  "channels22/discovery/logs.json": ("a27ff42ab4dd368b0387eac4abce4040521b5bf98039b80cde1343e6d033839e", "cohorts"),
  "channels22/external-logs/logs.json": ("43ed39495392a0d0df06c24aed9ce928db15d8d466f1615792a8fb2031ce9dec", "cohorts"),
}
RECEIPT = "sha256:16cb0d198b74c895f3e5ce88e50ab0e661d4fba93a683fd3f92a0f30fb73bbe9"


def sources(parent):
  for path, (token, field) in EXTRAS.items():
    file = parent / path
    check(seal(file) == "sha256:" + token, "Retrieval log changed")
    for release, summary in read(file)[field].items():
      for key, meta in summary["files"].items():
        if "seal" in meta:
          yield file.parent / release / key, meta
  current = parent / "channels22"
  receipt = current / "reception-all.json"
  check(seal(receipt) == RECEIPT, "Source inventory changed")
  for name, scope in read(receipt)["records"].items():
    p = current / "receipts" / (name + ".json")
    check(seal(p) == scope["digest"], "Record changed")
    records = read(p)["manifest"]
    check(len(records) == scope["files"], "Changed membership")
    for key, meta in records.items():
      yield current / "inputs" / name / key, meta


def archive(home):
  os.umask(0o077)
  path = home / "measurements.tar.gz"
  with TemporaryDirectory(dir=home) as tmp:
    root = Path(tmp) / "sealed"
    labels = Counter()
    for f, m in sources(home.parent):
      check(
        f.is_file() and f.resolve() == f and f.stat().st_size == m["bytes"] and seal(f) == m["seal"], "Original changed"
      )
      target = root / f.relative_to(home.parent)
      check(not target.exists(), "Repeated member")
      target.parent.mkdir(parents=True, exist_ok=True)
      shutil.copyfile(f, target)
      check(seal(target) == m["seal"], "Corrupt copy")
      labels[f.name] += 1
    info = ps.pack(root, path)
    check(ps.pack(root, Path(tmp) / path.name) == info, "Different archive on repetition")
  result = dict(
    format="texsys.meter.custody/1",
    archive=info,
    inventory=RECEIPT,
    receipts={k: "sha256:" + t for k, (t, _) in EXTRAS.items()},
    method=seal(Path(__file__)),
    kinds=dict(labels),
  )
  print(save(home / "custody.json", result), info, labels, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("directory", type=Path)
  archive(p.parse_args().directory.resolve())
