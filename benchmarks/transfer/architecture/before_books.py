"""Evaluate the preserved multi-source pipeline without supplying a structural index or manual field tags."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import sys
import shutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import library_sources as s  # noqa:E402
from library_sources import check, save, load, file_sha, fingerprint, freeze, ENTRY, SPLITS  # noqa:E402
import factory  # noqa:E402
from runtime import partition  # noqa:E402

CATALOG = "sha256:cb9e6c96e2cad4ecdbf6198cbaad4753f11530c0e091e7aac5c3614f10c97427"


def read(file):
  return load(file, max_bytes=128 << 20)


def library(home, token):
  path = home / "library.json"
  check(token and file_sha(path) == token and file_sha(home / "enrolled.json") == CATALOG, "Unbound library")
  books = read(path)
  enrolled = read(home / "enrolled.json")
  check(
    books["enrollment"] == CATALOG
    and enrolled["method"] == file_sha(Path(s.__file__))
    and enrolled["protocol"] == file_sha(HERE / "protocol.md")
    and books["books"].keys() == enrolled["books"].keys(),
    "Selection changed",
  )
  expected = {}
  for key, info in books["books"].items():
    meta = enrolled["books"][key]
    check(
      info["root"] == meta["url"] and info["split"] == meta["split"] and key == s.identifier(meta["url"]),
      "Unexpected book",
    )
    for url, entry in info["files"].items():
      if "seal" in entry:
        check(url == entry["url"] and Path(entry["name"]).stem == s.identifier(url), "Different chapter")
        expected[key + "/" + entry["name"]] = dict(seal=entry["seal"], bytes=entry["bytes"])
  check(expected == partition.inventory(home / "books")["entries"], "Archive changed")
  return books["books"]


def material(home, books, split):
  target = home / "raw" / split
  panel = {k: d for k, d in books.items() if d["split"] == split}
  labels = {k for k, v in panel.items() if v["available"]}
  if not target.exists():
    target.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=home) as tmp:
      raw = Path(tmp) / "incoming"
      for k in sorted(labels):
        shutil.copytree(home / "books" / k, raw / k)
      raw.rename(target)
  entries = partition.inventory(target)["entries"]
  reference = {
    key + "/" + m["name"]: dict(seal=m["seal"], bytes=m["bytes"])
    for key, v in panel.items()
    for m in v["files"].values()
    if "seal" in m
  }
  check(entries == reference and {d.name for d in target.iterdir()} == labels, "Staged material changed")
  return panel, target, entries


def before(home, token, split):
  check(fingerprint(freeze()) == ENTRY, "Different prior pipeline")
  books = library(home, token)
  panel, raw, entries = material(home, books, split)
  root = home / "earlier"
  dest = root / split
  root.mkdir(exist_ok=True)
  t = perf_counter()
  if not dest.exists():
    factory.build(raw, dest, ENTRY, workers=3)
  path = dest / "receipt.json"
  prior = file_sha(path)
  stamp = read(path)
  replay = factory.verify(raw, dest, prior, 3)
  check(stamp["engine"] == ENTRY and replay["content"] == stamp["tree"]["semantic"], "Different content after replay")
  facts = read(dest / "run/report.json")
  check(
    {g["source"] for g in facts["groups"].values()} == {k for k, v in panel.items() if v["available"]}, "Book omitted"
  )
  info = dict(
    format="texsys.architecture.prior/1",
    method=file_sha(Path(__file__)),
    catalog=CATALOG,
    exposure=token,
    split=split,
    engine=ENTRY,
    groups=sorted(panel),
    manifest=fingerprint(entries),
    receipt=prior,
    original=replay["content"],
    summary=file_sha(dest / "run/report.json"),
    replayed=True,
  )
  result = save(root / (split + "-pins.json"), info)
  print(split, result, round(perf_counter() - t, 4), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("token")
  p.add_argument("split", nargs="*", default=list(SPLITS))
  args = p.parse_args()
  for phase in args.split:
    check(phase in SPLITS, "Unknown selection")
    before(args.home.resolve(), args.token, phase)
