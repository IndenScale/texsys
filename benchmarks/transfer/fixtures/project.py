"""Materialize sealed manufacturer downloads under their own file names. Use product folders as scope, never as data."""

from __future__ import annotations
from argparse import ArgumentParser
import json
from pathlib import Path
import sys
from time import perf_counter
from urllib.parse import unquote, urlsplit

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
from obtain import write, file_sha, digest, BASE  # noqa: E402

CATALOG = "sha256:b14d3c8746055d3170d8a9645b6e84b038e03f778ccd1a8aed7099f0fa52cd14"
DOWNLOADS = {
  "raw": "sha256:048c8190cd44184fd72c8eb70811a4215c024377d9217abe52ec7dde52d3c0c5",
  "sheets": "sha256:f3ec014ab6aef175c4f2bd9049eb4e1f28eaa7d1ef7576e283942d27dcfcd73d",
}
BEFORE = "sha256:ddebd960b0b6919ee2966d36d75a2497299bf0ebd2a4017f3a87648bc035ecc2"


def checked(filename, expected):
  if file_sha(filename) != expected:
    raise ValueError("Pinned source differs")
  return json.loads(filename.read_bytes())


def issue(work, split):
  start = perf_counter()
  pool = checked(work / "pool.json", CATALOG)
  if any(
    file_sha(HOME / path) != pool[key]
    for path, key in (("obtain.py", "program"), ("protocol.md", "protocol"), ("../intake/panel.py", "library"))
  ):
    raise ValueError("Selection changed")
  chosen = {k: r for k, r in pool["records"].items() if r["split"] == split}
  result = {}
  named = work / "intake" / split
  if named.exists():
    raise ValueError("Use fresh input scope")
  for k in chosen:
    (named / k).mkdir(parents=True)
  for name, seal in DOWNLOADS.items():
    receipt = checked(work / name / "receipt.json", seal)
    if receipt["source"] != CATALOG or name == "sheets" and receipt["program"] != file_sha(HOME / "companion.py"):
      raise ValueError("Companion issue changed")
    expected = set()
    for row in receipt["records"]:
      k = row["product"]
      if k not in chosen:
        continue
      url = row["url"]
      if not url.startswith(BASE) or row["file"] != digest(url.encode())[7:] + ".data":
        raise ValueError("File was not in this acquisition")
      if name == "raw" and url not in chosen[k]["links"]:
        raise ValueError("Unscheduled DXF")
      if row["status"] != "received":
        raise ValueError("Failed transport retained in acquisition receipt")
      title = unquote(urlsplit(url).path.split("/")[-1])
      if (
        not title
        or Path(title).name != title
        or any(ord(c) < 32 or c == "\\" for c in title)
        or Path(title).suffix.casefold() != (".dxf" if name == "raw" else ".pdf")
      ):
        raise ValueError("Unsafe asset")
      source = work / name / split / k / row["file"]
      expected.add(source)
      target = named / k / title
      if file_sha(source) != row["digest"]:
        raise ValueError("Stale acquisition")
      with target.open("xb") as f:
        f.write(source.read_bytes())
      if file_sha(target) != row["digest"]:
        raise ValueError("Unstable disk copy")
      result[f"{k}/{title}"] = dict(link=url, file=row["file"], seal=row["digest"], size=row["size"])
    if expected != set((work / name / split).glob("*/*")):
      raise ValueError("Unexpected entries")
  if sum(1 for k in result if k.lower().endswith(".dxf")) != sum(len(r["links"]) for r in chosen.values()):
    raise ValueError("Unaccounted DXF")
  prior = json.loads((work / ("old-" + split + ".json")).read_bytes())
  if prior["engine"] != BEFORE:
    raise ValueError("Unfrozen baseline")
  target = work / ("project-" + split + ".json")
  write(
    target,
    dict(
      pool=CATALOG,
      downloads=DOWNLOADS,
      program=file_sha(Path(__file__)),
      split=split,
      entries=result,
      scopes=len(chosen),
      previous=prior,
      ms=round((perf_counter() - start) * 1000, 4),
    ),
  )
  print(split, len(chosen), len(result), file_sha(target))


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("work", type=Path)
  a.add_argument("split", choices=["dev", "reserve"])
  p = a.parse_args()
  issue(p.work.resolve(), p.split)
