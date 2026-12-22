"""Parse bounded, typed columns in a pinned manufacturer's PDF. Retain point, unit, cell and page."""

from __future__ import annotations
from decimal import Decimal
from io import BytesIO
import re
import pdfplumber
from texsys.environments.contracts import require
from intake import digest

RATING = re.compile(r"([1-9]\d{0,4}) kW at ([\d.]+) ?°F \(([\d.]+) ?°C\) Approach Temperature Difference \(ATD\)")
SIZE = re.compile(r"\(([1-9]\d{1,4}) ?mm x ([1-9]\d{1,4}) ?mm x ([1-9]\d{1,4}) ?mm\)")
LABEL = re.compile(r"([a-zA-Z0-9][a-zA-Z0-9/ .+\-_]{1,69}) Specification:")


def parse_column(label, duty, shape):
  ident = LABEL.fullmatch(label)
  rated = RATING.fullmatch(duty)
  dims = SIZE.findall(shape)
  require(ident and rated and len(dims) == 1, "catalog_state_or_units")
  c = Decimal(rated[3])
  require(Decimal(rated[2]) * 5 == 9 * c and 0 < c <= 20 and c * 1000 == int(c * 1000), "inconsistent_approach")
  h, w, d = map(int, dims[0])
  require(max(h, w, d) <= 10000 and min(h, w, d) >= 100, "dimensions_out_of_bounds")
  return dict(model=ident[1], kw=int(rated[1]), approach_mk=int(1000 * c), height_mm=h, width_mm=w, depth_mm=d)


def locate(column, page, row, cell):
  return dict(page=page, cell=[row, column], hash=digest(cell.encode()))


def parse(page, number, table):
  values = table.extract()
  positions = {}
  for i, line in enumerate(values):
    if not line or not line[0]:
      continue
    field = " ".join(line[0].split())
    if field == "Nominal Cooling Capacity" or field.startswith("Dimensions (H x W x D)"):
      name = field.split(" ")[0]
      require(name not in positions, "ambiguous_catalog_row")
      positions[name] = i
  if not positions:
    return None
  require(set(positions) == {"Nominal", "Dimensions"} and positions["Nominal"] == 0, "partial_table")
  cells = table.rows[0].cells
  require(3 <= len(cells) <= 5 and all(cells), "ambiguous_catalog_columns")
  objects = []
  for j, rect in enumerate(cells[1:], 1):
    a, b, c, d = rect
    label = page.crop((a, max(0, b - (d - b) * 1.2), c, b)).extract_text().strip()
    rating = values[0][j]
    i = positions["Dimensions"]
    shape = values[i][j]
    require(
      rating
      and shape
      and table.rows[i].cells[j]
      and abs(table.rows[i].cells[j][0] - a) < 0.25
      and abs(table.rows[i].cells[j][2] - c) < 0.25,
      "shifted_catalog_column",
    )
    info = parse_column(label, " ".join(rating.split()), " ".join(shape.split()))
    evidence = [locate(j, number, k, v) for k, v in ((-1, label), (0, rating), (i, shape))]
    objects.append((info, evidence))
  require(len({x["model"] for x, _ in objects}) == len(objects), "duplicate_specification")
  return objects


def ingest(raw, expected):
  require(len(raw) <= 10_000_000 and digest(raw) == expected and raw.startswith(b"%PDF-"), "catalog_pin")
  collected = []
  with pdfplumber.open(BytesIO(raw)) as book:
    require(1 <= len(book.pages) <= 32, "catalog_length")
    for n, page in enumerate(book.pages, 1):
      for table in page.find_tables():
        rows = parse(page, n, table)
        if rows:
          collected.append(rows)
  require(len(collected) == 1, "catalog_selection")
  pairs = collected[0]
  return dict(source=digest(raw), entries=[r for r, t in pairs], trace=[t for r, t in pairs])
