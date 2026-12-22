"""Verify and materialize indexed official pages as plain UTF-8 text. No editing, section picking or field annotations."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json

from sample import HERE, file_sha, write, selected

PIN = "sha256:7e6747d82a4379939309a46300282dd045f827f5d249c15ff623ba3c5f0c73d2"


def convert(first, cache, out):
  selection = first / "selection.json"
  obj = json.loads(selection.read_bytes())
  if (
    file_sha(selection) != PIN
    or file_sha(HERE / "public.tsv") != obj["inventory"]
    or file_sha(HERE / "protocol.md") != obj["protocol"]
  ):
    raise ValueError("Wrong preselected registry")
  records = selected()
  if records != obj["records"]:
    raise ValueError("Incompatible IDs")
  out.mkdir(parents=True, exist_ok=False)
  measurements = Counter()
  result = {}
  for code, v in records.items():
    src = cache / (code + ".source")
    if not src.is_file():
      result[code] = dict(v, acquisition="not_found")
      measurements[v["split"] + "/absent"] += 1
      continue
    page = json.loads(src.read_bytes())
    lines = page["lines"]
    if page["source"] != v["url"] or page["medium"] != "indexed-public-page":
      raise ValueError("Foreign snapshot")
    body = "\n".join(text for n, text in lines) + "\n"
    complete = [n for n, _ in lines] == list(range(page["expected"]))
    status = "received" if complete and v["title"] in body and "节能" in body and "\x00" not in body else "incomplete"
    row = dict(v, acquisition=status, archive=file_sha(src), expected=page["expected"], lines=len(lines))
    if status == "received":
      name = v["split"] + "/" + code + ".raw"
      dest = out / name
      dest.parent.mkdir(exist_ok=True)
      with dest.open("xb") as f:
        f.write(body.encode("utf-8"))
      row.update(digest=file_sha(dest), path=name, bytes=dest.stat().st_size)
    result[code] = row
    measurements[v["split"] + "/" + status] += 1
  snapshot = out / "snapshot.json"
  write(
    snapshot,
    dict(
      format="texsys.declarations.indexed/1",
      selection=PIN,
      method=file_sha(HERE / "snapshot.py"),
      source="indexed-public-page",
      records=result,
    ),
  )
  print(dict(measurements), file_sha(snapshot))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  for k in ("initial", "cache", "out"):
    p.add_argument(k, type=Path)
  a = p.parse_args()
  convert(a.initial, a.cache, a.out)
