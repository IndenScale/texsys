"""Content-only inventory for the four shared public design kits. Never extract or load a BIM component."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from zipfile import ZipFile
import stat
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from prior_reader import INDEX, ACQUIRED, read, file_sha, check, sign  # noqa:E402
from inventory import digest  # noqa:E402


def inspect(path):
  check(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 256 * 1024**2, "Unknown kit")
  result = []
  with ZipFile(path) as pack:
    members = pack.infolist()
    check(0 < len(members) <= 512 and sum(v.file_size for v in members) <= 512 * 1024**2, "Unbounded archive")
    for f in members:
      check(
        not f.is_dir()
        and not stat.S_ISLNK(f.external_attr >> 16)
        and not (f.flag_bits & 1)
        and 0 < f.file_size <= 128 * 1024**2,
        "Unknown member",
      )
      kind = Path(f.filename).suffix.lower()
      check(kind in {".rfa", ".rvt", ".pdf"}, "Unregistered format")
      with pack.open(f) as inp:
        data = inp.read(f.file_size + 1)
      check(
        len(data) == f.file_size and data.startswith(b"%PDF-" if kind == ".pdf" else bytes.fromhex("D0CF11E0A1B11AE1")),
        "Signature mismatch",
      )
      result.append(dict(extension=kind[1:], content=digest(data), bytes=len(data), ordinal=len(result)))
  return dict(archive=file_sha(path), bytes=path.stat().st_size, members=result)


def inventory(home):
  check(
    file_sha(home / "registered.json") == INDEX and file_sha(home / "received.json") == ACQUIRED, "Collection changed"
  )
  kits = read(home / "registered.json")["kit_ids"]
  check([digest(v.encode()) for v in read(home / "public-kits.json")] == kits, "Folder order changed")
  base = read(home / "received.json")["delivery"]
  cards = {r["digest"]: u for u, r in base.items() if r["canonical"] == u}
  report = {key: inspect(home / f"kit-approved-{i}.zip") for i, key in enumerate(kits)}
  for kit in report.values():
    kit["also_registered"] = sorted({cards[v["content"]] for v in kit["members"] if v["content"] in cards})
  all_files = [v for k in report.values() for v in k["members"]]
  unique = {v["content"]: v["extension"] for v in all_files}
  return dict(
    format="texsys.plant.kit-media/1",
    registration=INDEX,
    receipt=ACQUIRED,
    program=file_sha(Path(__file__)),
    folders=report,
    total=dict(Counter(v["extension"] for v in all_files)),
    unique=dict(Counter(unique.values())),
    repeat_entries=len(set(unique) & cards.keys()),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  w = p.parse_args().home.resolve()
  r = inventory(w)
  print(r["total"], r["unique"], r["repeat_entries"], sign(w / "kits.json", r))
