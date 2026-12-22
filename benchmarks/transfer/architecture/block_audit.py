"""Retain the original whole-table OCR comparison, including sensitivity to crop rounding."""

from pathlib import Path
from argparse import ArgumentParser
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import optical as eye  # noqa:E402


def diagnostic(pdf, page, table, grid):
  x, y, u, v = table.bbox
  coords = (round(2 * x), round(2 * y), round(2 * (u - x)), round(2 * (v - y)))
  args = [str(eye.PDF), "-singlefile", "-f", str(page.page_number), "-r", "144"]
  for k, value in zip(["-x", "-y", "-W", "-H"], coords, strict=True):
    args.extend((k, str(value)))
  raster = subprocess.run([*args, "-png", str(pdf)], capture_output=True, check=True, timeout=90).stdout
  raw = eye.read_block(raster)
  rows = [[int(j) for j in s.split()] for s in raw.splitlines() if re.fullmatch("[0-9 ]{1,256}", s)]
  first = {r[0]: r for r in grid.rows}
  contrasts = []
  for row in rows:
    original = first.get(str(row[0]))
    if original and len(original) == len(row):
      for i, (display, found) in enumerate(zip(original, row, strict=True)):
        if display != str(found):
          contrasts.append(dict(row=row[0], column=i, extracted=display, read=found))
  return dict(
    region=grid.source,
    coords=coords,
    source=eye.file_sha(pdf),
    cells=grid.shape,
    pixels=eye.tables.lib.digest(raster),
    block=eye.tables.lib.digest(raw.encode()),
    numbers=rows,
    discrepancies=contrasts,
  )


def scan(home):
  records = []
  for k, d in eye.base.library(home, eye.SOURCE).items():
    if d["split"] != "dev":
      continue
    for raw in d["files"].values():
      if raw.get("kind") != "pdf":
        continue
      f = home / "books" / k / raw["name"]
      eye.tables.pdf(f.read_bytes(), lambda page, table, grid: records.append(diagnostic(f, page, table, grid)))
  receipt = eye.save(
    home / "block-audit.json",
    dict(
      method=eye.file_sha(Path(__file__)),
      library=eye.SOURCE,
      reading=eye.file_sha(home / "visual/dev.json"),
      results=records,
    ),
  )
  print(receipt, [r["discrepancies"] for r in records], flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  scan(parser.parse_args().home.resolve())
