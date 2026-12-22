"""Select only public hardware links from the pinned QMK archive. No archive extraction."""

from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
import sys
import tarfile

HERE = Path(__file__).resolve().parent
PREV = HERE.parent / "provenance"
sys.path.insert(0, str(PREV))
import register_links as prior  # noqa:E402
import acquire_links as acq  # noqa:E402
from register_links import check, read, file_sha, digest, sign  # noqa:E402

QMK = "sha256:c3121e0ff4583a63e9d8bc80989dad76d14e525050b0af0af362fa6b1282ff73"
PREFIX = "qmk_firmware-8c04f471f6ddb0aefb06230c090d297ef00cfdda/keyboards/"
POOL = "sha256:093984a68d8a2e74411f188eb8335a83da1543b63e6d36eb24df8d310f0ab5ef"
LABELS = (b"hardware supported", b"hardware availability")


def program():
  return {
    p.name: file_sha(p)
    for p in (
      Path(__file__),
      HERE / "protocol.md",
      Path(prior.__file__),
      Path(acq.__file__),
      prior.FACTORY / "intake.py",
      prior.FACTORY / "time_series/uv.lock",
    )
  }


def previous(w):
  src = w.parent / "links32"
  check(file_sha(src / "selection.json") == acq.SELECTION and file_sha(src / "pool.json") == POOL, "Changed population")
  known, files = prior.known()
  return known | set(read(src / "selection.json")["projects"]), dict(files, links32=acq.SELECTION, pool=POOL)


def citations(data):
  offset = 0
  for line in data.splitlines(keepends=True):
    terms = [s.decode() for s in LABELS if s in line.lower()]
    if terms:
      for k, (start, end) in prior.references(line):
        yield k, [start + offset, end + offset, terms]
    offset += len(line)


def index(w):
  path = w.parent / "corpus/qmk_firmware.tgz"
  check(file_sha(path) == QMK, "Wrong archive")
  old, files = previous(w)
  seen = {}
  rows = defaultdict(list)
  with tarfile.open(path, "r|gz") as t:
    for m in t:
      if not m.isfile() or not m.name.startswith(PREFIX) or m.name.split("/")[-1].lower() != "readme.md":
        continue
      name = m.name[len(PREFIX) :]
      check(name not in seen and 0 <= m.size <= 4 * 1024**2, "Unexpected readme")
      data = t.extractfile(m).read()
      check(len(data) == m.size, "Short read")
      seen[name] = digest(data)
      for k, loc in citations(data):
        rows[k].append([name, *loc])
  return dict(
    format="texsys.qmk-hardware-links/1",
    scripts=program(),
    source=QMK,
    prefix=PREFIX,
    previous=files,
    inventory=seen,
    projects={k: v for k, v in rows.items() if k not in old},
    excluded={k: v for k, v in rows.items() if k in old},
  )


def verify(w, pin):
  path = w / "selection.json"
  check(file_sha(path) == pin, "Source registry changed")
  data = read(path)
  check(data == index(w), "Selection replay failed")
  return data


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  w = p.parse_args().home.resolve()
  plan = index(w)
  print(
    {k: len(plan[k]) for k in ("inventory", "projects", "excluded")}, len({k.split("/")[0] for k in plan["projects"]})
  )
  print(sign(w / "selection.json", plan))
