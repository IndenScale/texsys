"""Offline reference measurement. No artwork or document text in the published observations."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
import re
import pymupdf as pdf

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs/evidence"
INDEX = DOC / "plant-sources.json"
METRICS = DOC / "plant-observations.json"


def measure(page):
  # Unitless paper-coverage proxy, normalized to the same longest side.
  raster = page.get_pixmap(matrix=pdf.Matrix(1200 / max(page.rect), 1200 / max(page.rect)), colorspace=pdf.csGRAY)
  data = raster.samples
  ink = sum(data.count(bytes([i])) for i in range(192))
  cells = 0
  for r in range(12):
    for c in range(16):
      x0, x1 = raster.width * c // 16, raster.width * (c + 1) // 16
      y0, y1 = raster.height * r // 12, raster.height * (r + 1) // 12
      cells += any(min(data[y * raster.width + x0 : y * raster.width + x1]) < 192 for y in range(y0, y1))
  spans = [
    s
    for b in page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]
    for line in b.get("lines", [])
    for s in line["spans"]
    if s["text"].strip()
  ]
  vectors = page.get_cdrawings()
  width = [p["width"] * 25.4 / 72 for p in vectors if p.get("width")]
  return {
    "paper_mm": [round(k * 25.4 / 72, 2) for k in (page.rect.width, page.rect.height)],
    "path_count": len(vectors),
    "text_runs": len(spans),
    "median_pen_mm": round(median(width), 3) if width else None,
    "ink_percent": round(100 * ink / len(data), 3),
    "occupied_cells_of_192": cells,
    "native_review": "candidate" if len(spans) >= 10 and len(vectors) >= 20 else "indeterminate",
  }


def orient(page, spec):
  """Apply presentation corrections in memory only, after measuring the unmodified source."""
  angle = spec.get("view_cw", 0)
  if angle not in {0, 90, 180, 270}:
    raise ValueError("view_cw must be a clockwise quarter turn")
  # show_pdf_page embeds a form XObject. Bake in /Rotate or the visible image can be clipped.
  page.set_rotation((page.rotation + angle) % 360)
  if page.rotation:
    page.remove_rotation()


def collect(files, proof=None):
  observations = []
  for item in files:
    if item["path"]:
      paths = [ROOT / item["path"]]
    else:
      paths = (ROOT / "refs/hvac").glob("**/*.pdf")
    matching = [p for p in paths if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == item["sha256"]]
    if not matching:
      raise ValueError(f"{item['id']}: document unavailable or digest changed")
    with pdf.open(matching[0]) as src:
      for spec in item["sheets"]:
        n = spec["page"]
        page = src[n - 1]
        observations.append({"id": item["id"], "page": n, "profile": spec["profile"], **measure(page)})
        if proof is not None:
          orient(page, spec)
          target = proof.new_page(width=842, height=595)
          target.insert_text((24, 24), f"{item['id']}   /   p.{n}     {spec['profile']}     {item['partition']}")
          target.show_pdf_page(pdf.Rect(20, 36, 822, 575), src, n - 1)
  return {
    "schema_version": 1,
    "reference": hashlib.sha256(INDEX.read_bytes()).hexdigest(),
    "measurement": f"pymupdf-{pdf.VersionBind}",
    "observations": observations,
  }


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--record", action="store_true")
  parser.add_argument("--local-book", action="store_true")
  options = parser.parse_args()
  files = json.loads(INDEX.read_text())
  proof = pdf.open() if options.local_book else None
  result = collect(files, proof)
  if options.record:
    serialized = json.dumps(result, ensure_ascii=False, indent=2)
    # Keep numeric paper dimensions on one line in the checked-in observations.
    serialized = re.sub(r'("paper_mm": )\[\s+([\d.]+),\s+([\d.]+)\s+\]', r"\1[\2, \3]", serialized)
    METRICS.write_text(serialized + "\n")
  elif result != json.loads(METRICS.read_text()):
    raise ValueError("Source measurements drifted. Inspect before recording.")
  if proof is not None:
    proof.set_toc(
      [[1, f"{r['profile']} / {r['id']} / {r['page']}", i] for i, r in enumerate(result["observations"], 1)]
    )
    proof.save(ROOT / "refs/drawings/atlas.pdf", garbage=4, deflate=True, no_new_id=True)
  print(f"{len(files)} documents / {len(result['observations'])} sheets verified")


if __name__ == "__main__":
  main()
