"""Recover a semantic column path per cell without flattening multiple physical scopes into one list."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re
import sys

from bs4 import BeautifulSoup
import pdfplumber
from pdfminer.pdfparser import PDFSyntaxError
from pdfminer.pdfdocument import PDFEncryptionError
from pdfminer.pdftypes import resolve1

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "time_series"))
import series_paths as lib  # noqa:E402
from series_paths import require, Outside, fingerprint  # noqa:E402


@lru_cache(maxsize=512)
def compact(s):
  return " ".join(s.split())


def words(tag):
  return compact(tag.get_text(" ", strip=True))


@dataclass(frozen=True)
class Grid:
  source: str
  # Explicit paths, one per terminal column. Preserve original row order.
  columns: tuple[tuple[str, ...], ...]
  rows: tuple[tuple[str, ...], ...]
  notes: tuple[str, ...]
  shape: str


def optical(rows):
  return fingerprint([[[a, b, re.sub(r"\s+", "", s)] for a, b, s in row] for row in rows])


def span(tag, key):
  v = tag.get(key, "1")
  require(re.fullmatch(r"[1-9][0-9]?", v), "invalid_span")
  return int(v)


def bounding(section):
  body = section.find_all("tr", recursive=False)
  require(1 <= len(body) <= 512, "row_limit")
  cells = {}
  max_width = 0
  for i, row in enumerate(body):
    j = 0
    for cell in row.find_all(["th", "td"], recursive=False):
      while (i, j) in cells:
        j += 1
      height = span(cell, "rowspan")
      width = span(cell, "colspan")
      require(j + width <= 64 and i + height <= len(body), "overflowing_span")
      value = words(cell)
      require(len(value) <= 2048, "oversized_label")
      for y in range(i, i + height):
        for x in range(j, j + width):
          require((y, x) not in cells, "overlapping_cell")
          cells[y, x] = (i, j, value)
      j += width
      max_width = max(max_width, j)
  require(max_width > 0 and len(cells) == len(body) * max_width, "ragged_grid")
  return [[cells[i, j] for j in range(max_width)] for i in range(len(body))]


def shown(tag):
  classes = set(str(c).casefold() for c in tag.get("class", []))
  require(
    not classes.intersection({"invisible", "hidden", "visually-hidden", "d-none", "sr-only", "collapse", "hide"})
    and not tag.has_attr("hidden")
    and not tag.has_attr("inert")
    and not tag.has_attr("aria-hidden")
    and not any(k.startswith("on") for k in tag.attrs),
    "hidden_or_scripted_table",
  )
  style = tag.get("style")
  require(
    style is None or tag.name == "col" and re.fullmatch(r"width:\s*[0-9]+(?:[.][0-9]+)?%\s*;?", style),
    "inline_table_style",
  )
  require(
    tag.name
    not in (
      "del",
      "s",
      "strike",
      "template",
      "noscript",
      "script",
      "details",
      "dialog",
      "svg",
      "sub",
      "iframe",
      "img",
      "style",
    ),
    "conditional_cell",
  )


def html_grid(table, idx):
  require(not table.find("table") and not table.find_parent("table"), "nested_table")
  for marker in [table, *table.parents, *table.find_all(True)]:
    shown(marker)
  heads = table.find_all("thead", recursive=False)
  bodies = table.find_all("tbody", recursive=False)
  require(
    len(heads) == len(bodies) == 1
    and not table.find(["tfoot"])
    and len(table.find_all("tr")) == len(heads[0].find_all("tr")) + len(bodies[0].find_all("tr")),
    "unclear_row_groups",
  )
  top = bounding(heads[0])
  require(1 <= len(top) <= 5, "header_depth")
  paths = []
  for path in zip(*top, strict=True):
    names = tuple(s for _, _, s in dict.fromkeys(path) if s)
    require(names, "unlabelled_column")
    paths.append(names)
  body = bounding(bodies[0])
  section = table.find_parent("section")
  notes = []
  data = []
  for row in body:
    require(len(row) == len(paths), "header_body_width")
    if len(set(row)) == 1:
      require(row[0][2].startswith(("¹", "*")), "merged_summary")
      notes.append(row[0][2])
    else:
      require(len(set(row)) == len(paths), "merged_quantity")
      data.append(tuple(c[2] for c in row))
  if section:
    for p in section.select("p"):
      if p.find_parent("table") or not p.find("sup"):
        continue
      if words(p).startswith(words(p.find("sup")) + " "):
        for element in [p, *p.parents, *p.find_all(True)]:
          shown(element)
        notes.append(words(p))
  shape = optical(
    [
      [(span(c, "rowspan"), span(c, "colspan"), words(c)) for c in row.find_all(["td", "th"], recursive=False)]
      for row in table.find_all("tr")
    ]
  )
  return Grid(f"table/{idx}", tuple(paths), tuple(data), tuple(notes), shape)


def relevant(text):
  value = compact(text).lower()
  return "spine" in value and "leaf" in value and ("cable" in value or "link" in value)


def parse_html(text, engine):
  doc = BeautifulSoup(text, engine)
  result = []
  ignored = {}
  tags = doc.find_all("table")
  require(len(tags) <= 256, "document_tables")
  for i, table in enumerate(tags):
    if not relevant(words(table)):
      continue
    try:
      result.append(html_grid(table, i))
    except Outside as e:
      ignored[str(i)] = str(e)
  return result, ignored, len(tags)


def html(raw):
  try:
    text = raw.decode("utf-8-sig")
  except UnicodeError:
    raise Outside("unknown_web_encoding") from None
  first = parse_html(text, "lxml")
  second = parse_html(text, "html.parser")
  require(first == second, "tree_parsers_disagree")
  return first


def table_in_book(t, location):
  matrix = t.extract()
  require(2 <= len(matrix) <= 512 and 2 <= len(matrix[0]) <= 64, "table_dimensions")
  require(all(v is not None for row in matrix for v in row), "pdf_span_unknown")
  require(all(len(row) == len(matrix[0]) for row in matrix), "pdf_missing_cells")
  matrix = [tuple(compact(c) for c in row) for row in matrix]
  require(all(matrix[0]), "pdf_partial_header")
  return Grid(
    location,
    tuple((name,) for name in matrix[0]),
    tuple(matrix[1:]),
    (),
    optical([[(1, 1, v) for v in row] for row in matrix]),
  )


def static_layers(entry):
  doc = resolve1(entry)
  if not doc:
    return True
  if not isinstance(doc, dict) or set(doc) != {"D", "OCGs"}:
    return False
  default = resolve1(doc["D"])
  if not isinstance(default, dict) or set(default) - {"Order", "RBGroups"} or default.get("RBGroups"):
    return False
  groups = resolve1(doc["OCGs"])
  if not isinstance(groups, list):
    return False
  for ref in groups:
    layer = resolve1(ref)
    if not isinstance(layer, dict):
      return False
    usage = resolve1(layer.get("Usage", {}))
    if not isinstance(usage, dict) or set(usage) != {"PageElement"}:
      return False
    element = resolve1(usage["PageElement"])
    if not isinstance(element, dict) or getattr(element.get("Subtype"), "name", "") != "BG":
      return False
  return True


def pdf(raw, optical_reader=None):
  grids = []
  blocked = {}
  count = 0
  try:
    with pdfplumber.open(BytesIO(raw)) as book:
      require(0 < len(book.pages) <= 256, "page_limit")
      require(
        not book.doc.encryption
        and not {"OpenAction", "AA", "AcroForm", "Names"}.intersection(book.doc.catalog)
        and static_layers(book.doc.catalog.get("OCProperties")),
        "conditional_document",
      )
      for p in book.pages:
        require(len(p.chars) <= 200000, "page_character_limit")
        if not relevant(p.extract_text() or ""):
          continue
        for i, t in enumerate(p.find_tables()):
          count += 1
          data = t.extract()
          if not relevant(" ".join(c for row in data for c in row if c)):
            continue
          loc = f"page/{p.page_number}/table/{i}"
          try:
            grid = table_in_book(t, loc)
            if optical_reader:
              optical_reader(p, t, grid)
            grids.append(grid)
          except Outside as exc:
            blocked[loc] = str(exc)
  except (PDFSyntaxError, PDFEncryptionError):
    raise Outside("unsupported_pdf") from None
  return grids, blocked, count


def extract(blob):
  if blob.startswith(b"%PDF-"):
    return pdf(blob)
  require(b"<html" in blob[:4096].lower(), "unknown_media")
  return html(blob)


def trace(grid):
  return fingerprint([grid.source, grid.columns, grid.rows, grid.notes, grid.shape])


__all__ = ["lib"]
