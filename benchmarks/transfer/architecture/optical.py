"""Obtain independent, externally pinned cell readings without executing supplied HTML or active document content."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from math import ceil, floor
from pathlib import Path
import json
import os
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import before_books as base  # noqa:E402
from library_sources import ROOT, check, file_sha, save, fingerprint, SPLITS  # noqa:E402

sys.path.insert(0, str(ROOT / "tools/environment_factory/architecture"))
import book_tables as tables  # noqa:E402

PDF = Path("/opt/homebrew/bin/pdftoppm")
OCR = Path("/opt/homebrew/bin/tesseract")
TRAINED = Path("/opt/homebrew/share/tessdata/eng.traineddata")
BROWSER = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
SOURCE = "sha256:4c555f4e33626ec7dfa059e9ab64104d4d66fda5bffb658104d5fdae90a1a9ca"


def raster(path, page, rect, scale=2, margin=0):
  x, y, u, v = rect
  bounds = (
    floor(scale * x + margin),
    floor(scale * y + margin),
    ceil(scale * (u - x) - 2 * margin),
    ceil(scale * (v - y) - 2 * margin),
  )
  check(min(bounds) >= 0 and max(bounds) < 32768 and 0 < bounds[2] * bounds[3] < 28_000_000, "Unsupported crop")
  args = [str(PDF), "-singlefile", "-f", str(page), "-r", str(int(72 * scale))]
  for flag, n in zip(("-x", "-y", "-W", "-H"), bounds, strict=True):
    args.extend([flag, str(n)])
  return subprocess.run([*args, "-png", str(path)], capture_output=True, check=True, timeout=90).stdout


def read_block(data, single=False):
  command = [str(OCR), "stdin", "stdout", "-l", "eng", "--psm", "7" if single else "6"]
  if single:
    command += ["-c", "tessedit_char_whitelist=0123456789"]
  env = dict(os.environ, TESSDATA_PREFIX=str(TRAINED.parent))
  return (
    subprocess.run(command, input=data, capture_output=True, check=True, env=env, timeout=30).stdout.decode().strip()
  )


def observe(home, source, page, t, grid):
  pixels = raster(source, page.page_number, t.bbox)
  image = tables.lib.digest(pixels)
  # A whole-block read loses column boundaries. It is a diagnostic only.
  plain = read_block(pixels)
  measurements = json.loads(
    subprocess.run([str(home / "visible-text")], input=pixels, capture_output=True, check=True, timeout=120).stdout
  )
  x, y, u, v = t.bbox
  content = []
  weak = 0
  empty = 0
  for i, row in enumerate(t.rows):
    line = []
    for bounds in row.cells:
      a, b, c, d = bounds
      hits = []
      for m in measurements:
        px = x + (u - x) * (m["left"] + 0.5 * m["width"])
        py = y + (v - y) * (m["top"] + 0.5 * m["height"])
        if a <= px < c and b <= py < d:
          hits.append((m["top"], m["left"], m["text"]))
      value = " ".join(s for _, _, s in sorted(hits))
      if not value and i:
        value = read_block(raster(source, page.page_number, bounds, 2.5, 2), True)
        weak += 1
      if not value:
        empty += 1
      line.append((1, 1, value))
    content.append(line)
  shape = tables.optical(content)
  return dict(
    source=grid.source,
    kind="pdf",
    image=image,
    block=tables.lib.digest(plain.encode()),
    numeric_lines=[
      [int(c) for c in line.split()] for line in plain.splitlines() if re.fullmatch(r"[0-9 ]{1,256}", line)
    ],
    missing=empty,
    fallbacks=weak,
    cells=sum(map(len, content)),
    shape=shape,
    match=shape == grid.shape and not empty,
  )


def screen(home, split):
  # Use a fresh browser context with network and scripts disabled.
  command = ["bun", str(HERE / "table_view.mjs"), str(home), split]
  return json.loads(subprocess.run(command, capture_output=True, check=True, timeout=180).stdout)


def capture(home, split):
  books = base.library(home, SOURCE)
  screen_info = screen(home, split)
  docs = {}
  counts = Counter()
  sheets = {}
  for key, book in books.items():
    if book["split"] != split:
      continue
    for target in book["files"].values():
      if "seal" not in target:
        continue
      path = home / "books" / key / target["name"]
      out = docs[target["seal"]] = {}
      if target["kind"] == "pdf":

        def inspect(page, t, grid):
          out[grid.source] = observe(home, path, page, t, grid)

        try:
          tables.pdf(path.read_bytes(), inspect)
        except tables.Outside as exc:
          sheets[target["seal"]] = str(exc)
      else:
        rendered = screen_info["records"][target["seal"]]
        for i, table in enumerate(rendered):
          frames = [[(v["rows"], v["cols"], v["words"]) for v in row] for row in table]
          visible = all(v["shown"] or not v["words"] for row in table for v in row)
          place = f"table/{i}"
          out[place] = dict(
            source=place, kind="html", shape=tables.optical(frames), match=visible, cells=sum(map(len, table))
          )
      counts.update([target["kind"]])
  binaries = {k.name: file_sha(k.resolve()) for k in [BROWSER, PDF, OCR, TRAINED, home / "visible-text"]}
  files = [
    Path(__file__),
    HERE / "table_view.mjs",
    HERE / "VisibleText.swift",
    Path(tables.__file__),
    HERE.parent / "declarations/bun.lock",
    HERE.parent / "declarations/package.json",
  ]
  tools = {str(f.relative_to(ROOT)): file_sha(f) for f in files}
  info = dict(
    format="texsys.architecture.views/1",
    materials=SOURCE,
    method=tools,
    tools=binaries,
    browser=screen_info["version"],
    split=split,
    findings=sheets,
    records=docs,
  )
  check(base.library(home, SOURCE) == books, "Input changed during reading")
  doc = save(home / "visual" / (split + ".json"), info)
  print(split, doc, dict(counts), fingerprint(tools), flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("split", choices=SPLITS)
  a = parser.parse_args()
  capture(a.home.resolve(), a.split)
