"""Seal the acquisition and decoder caches for an independent offline reconstruction of each experiment."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import shutil

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "architecture"), str(HERE)]
import model_books as books  # noqa:E402
from model_books import pack, file_sha, check, save, read  # noqa:E402
from harbor_pack import inventory  # noqa:E402


def select(root, experiment):
  if experiment == "racks23":
    b = books.sourcebook
    b.base.library(root, b.SOURCE)
    for phase in b.SPLITS:
      b.history(root, phase)
      b.valid(root, books.POLICY)
    names = "books index events enrolled.json library.json captions visual"
    pin = b.SOURCE
  else:
    pin = "sha256:caf12d144b709bdf1e94a49215d8477b03c61d70f43380d1ef2124d86e671321"
    check(file_sha(root / "pool.json") == pin, "Changed collection")
    roster = read(root / "pool.json")
    for kind in ("qmk", "via"):
      for name in ("catalog", "replay"):
        src = root / name
        check(file_sha(src / (kind + ".json")) == roster["sources"][kind], "Catalog changed")
        entries = read(src / (kind + ".json"))["entries"]
        for item in entries.values():
          check(file_sha(src / kind / (item["token"] + ".json")) == item["view"], "Changed derived view")
    names = "catalog replay pool.json raw"
  return pin, names.split()


def stage(root, inputs, dest):
  for name in inputs:
    if name == "captions":
      for step in ("dev", "first", "second"):
        (dest / name).mkdir(exist_ok=True)
        shutil.copyfile(root / name / (step + ".json"), dest / name / (step + ".json"))
    elif (root / name).is_dir():
      snapshot = inventory(root / name)
      shutil.copytree(root / name, dest / name)
      check(snapshot == inventory(dest / name) == inventory(root / name), "Material changed while copying")
    else:
      check(not (root / name).is_symlink() and (root / name).is_file(), "Invalid source")
      shutil.copyfile(root / name, dest / name)
      check(file_sha(root / name) == file_sha(dest / name), "Copy failed")


def run(parent, experiment):
  root = parent / experiment
  pin, inputs = select(root, experiment)
  filename = experiment + ".tar.gz"
  with TemporaryDirectory(dir=root) as tmp:
    folder = Path(tmp)
    corpus = folder / "originals"
    corpus.mkdir()
    stage(root, inputs, corpus)
    first = pack(corpus, folder / filename)
    restored = root / filename
    if not restored.exists():
      check(pack(corpus, restored) == first, "Repeated export differs")
    else:
      check(file_sha(restored) == first["archive"], "Stored archive corrupted")
  receipt = dict(
    format="texsys.acquisition.archive/1",
    scope=experiment,
    bindings=pin,
    selection=inputs,
    producer=file_sha(Path(__file__)),
    archive=first,
  )
  print(save(root / "material.json", receipt), first, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("parent", type=Path)
  p.add_argument("experiment", choices=("views21", "racks23"))
  a = p.parse_args()
  run(a.parent.resolve(), a.experiment)
