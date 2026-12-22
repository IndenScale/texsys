"""Bind published bytes and the previous raw run before inspecting any partition."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(FACTORY / "annual")]
import annual_rows as doc  # noqa:E402
from series_paths import file_sha, check, load, write, fingerprint  # noqa:E402

PREVIOUS = "sha256:b98bb0f5c969e1ad68ec0dc3e30cec127f6226e078d0d48ba053d2fcfb5fb7cd"
ENGINE = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"
SOURCE = "sha256:e56694738f05a0b3872d9392fc5759e0ae47b224c32936dee4bcda7932c6882b"
URL = "https://rechenzentrumsregister.bund.de/api/portal-d/datacenters/export/download"


def save(path, item):
  if not path.exists():
    write(path, item)
  check(fingerprint(load(path, max_bytes=128 * 1024**2)) == fingerprint(item), "Cannot replace a signed record")
  return file_sha(path)


def capture(home):
  path = home / "v18-first/receipt.json"
  check(file_sha(path) == PREVIOUS and load(path)["engine"] == ENGINE, "Old receipt changed")
  source = home / "source/annual.xlsx"
  check(file_sha(source) == SOURCE, "Source changed")
  manifest, rows = doc.read(source.read_bytes())
  check(manifest["raw"] == SOURCE == file_sha(source), "Source changed during ingestion")
  receipt = dict(
    format="texsys.annual.enrollment/1",
    origin=URL,
    previous=PREVIOUS,
    policy=file_sha(HERE / "protocol.md"),
    program=file_sha(Path(__file__)),
    index=fingerprint(manifest),
    members=manifest,
  )
  return receipt, rows


def verify(home, pin):
  receipt, rows = capture(home)
  source = home / "cohort.json"
  check(
    pin and file_sha(source) == pin and fingerprint(load(source)) == fingerprint(receipt), "Group selection changed"
  )
  return receipt["members"], rows


if __name__ == "__main__":
  ap = ArgumentParser(description=__doc__)
  ap.add_argument("home", type=Path)
  a = ap.parse_args()
  home = a.home.resolve()
  report, records = capture(home)
  print(report["members"]["counts"], save(home / "cohort.json", report))
