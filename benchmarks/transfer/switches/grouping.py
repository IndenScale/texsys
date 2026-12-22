"""Rebuild the predeclared group boundary using only the registry, original bytes and anonymous member IDs."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from before_force import corpus, seal, check, partition, write  # noqa: E402

ACQUIRED = "sha256:8a4ddf9b05ad85fcfb0abe297e896279728e11ae52be91d02070df22c8569742"


def group(home, fold):
  _, records = corpus(home, ACQUIRED)
  expect = {
    row["group"] + "/" + key: dict(bytes=row["bytes"], seal=row["seal"])
    for key, row in records.items()
    if row["split"] == fold
  }
  root = home / "sets" / fold
  if not root.exists():
    root.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=root.parent) as tmp:
      unit = Path(tmp) / "data"
      for relative in expect:
        dest = unit / relative
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(home / "originals" / fold / dest.name, dest)
      check(partition.inventory(unit)["entries"] == expect, "Bad group copy")
      unit.rename(root)
  check(partition.inventory(root)["entries"] == expect, "Broken membership")
  return root, expect


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("split", choices=["dev", "reserve"])
  a = parser.parse_args()
  home = a.home.resolve()
  root, members = group(home, a.split)
  path = home / ("sets-" + a.split + ".json")
  check(not path.exists(), "Keep original snapshot")
  write(
    path,
    dict(
      format="texsys.measured.duties/1", split=a.split, members=members, source=ACQUIRED, program=seal(Path(__file__))
    ),
  )
  print(seal(path))
