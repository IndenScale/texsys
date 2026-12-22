"""Copy unchanged raw bytes into one isolated source scope per publisher site. No domain fields required."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter
import json

from acquire import REPO, REVISION, HERE, STUDY, file_sha, FILES

PIN = "sha256:7be1bb9bd89125cf6477b43b66f4c4cc1bbaf23620c518f3543fda7645a7578a"


def project(work, split):
  start = perf_counter()
  manifest = work / "batch.json"
  m = json.loads(manifest.read_bytes())
  if (
    file_sha(manifest) != PIN
    or m["collector"] != file_sha(HERE / "acquire.py")
    or m["protocol"] != file_sha(HERE / "protocol.md")
    or m["library"] != file_sha(STUDY / "intake/panel.py")
  ):
    raise ValueError("Source registry changed")
  if (m["repository"], m["revision"]) != (REPO, REVISION):
    raise ValueError("Not the expected source")
  group = m["batches"][split]
  seen = {}
  folder = work / split
  for name, row in group["records"].items():
    raw = work / "refs" / row["file"]
    if not FILES.fullmatch(row["file"]) or file_sha(raw) != row["digest"]:
      raise ValueError("Source drift")
    anonymous = "S" + str(1 + row["site"]).zfill(2)
    target = folder / anonymous / name
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
      with target.open("xb") as f:
        f.write(raw.read_bytes())
    if file_sha(target) != row["digest"]:
      raise ValueError("Wrong bytes")
    seen.setdefault(anonymous, []).append(name)
  if {f.name for f in folder.iterdir()} != seen.keys() or any(
    sorted(files) != sorted(f.name for f in (folder / site).iterdir()) for site, files in seen.items()
  ):
    raise ValueError("Folder contamination")
  print(len(seen), sum(map(len, seen.values())), round(perf_counter() - start, 4))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("split", choices=["dev", "reserve"])
  a = p.parse_args()
  project(a.work.resolve(), a.split)
