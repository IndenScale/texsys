"""Read a measured column up to the next spanning section header, with independent geometry and text checks."""

from __future__ import annotations
from dataclasses import dataclass
from io import BytesIO
import re

import pdfplumber
import pypdfium2 as pdfium
from texsys.environments.contracts import require
from texsys.evidence import canonical_json_digest as fingerprint


@dataclass(frozen=True)
class Labels:
  table: re.Pattern
  field: str
  identifier: re.Pattern
  next_section: re.Pattern
  repeat: str


def compact(text):
  return " ".join((text or "").split())


def scope(rows, cells, labels):
  require(len(rows) == len(cells) and len(rows) >= 3, "short_named_table")
  size = len(rows[1])
  require(2 <= size <= 20 and all(len(line) == size for line in [*rows, *cells]), "uneven_table_grid")
  require(labels.table.fullmatch(compact(" ".join(x or "" for x in rows[0]))), "ambiguous_table_heading")
  columns = [i for i, x in enumerate(rows[1]) if compact(x).casefold() == labels.field.casefold()]
  require(len(columns) == 1 and columns[0] > 0, "unknown_measured_column")
  col = columns[0]
  header = cells[1][col]
  require(header is not None, "missing_header_boundary")
  right = max(x[2] for x in cells[1] if x)
  boundary = None
  active = []
  auxiliary = []
  ids = set()
  for i, line in enumerate(rows[2:], 2):
    matches = [j for j, x in enumerate(line) if labels.next_section.fullmatch(compact(x))]
    if matches:
      require(boundary is None and len(matches) == 1, "multiple_section_changes")
      j = matches[0]
      require(
        all(
          k == j or not compact(x) or (k == 0 and compact(x).casefold() == labels.repeat.casefold())
          for k, x in enumerate(line)
        ),
        "section_with_embedded_data",
      )
      box = cells[i][j]
      require(box and box[0] < header[0] and abs(box[2] - right) <= 0.1, "false_spanning_header")
      boundary = (i, j)
      continue
    token = compact(line[0]).replace(" ", "").casefold()
    require(labels.identifier.fullmatch(token) and token not in ids, "ambiguous_row_identity")
    ids.add(token)
    if boundary:
      auxiliary.append(i)
      continue
    box = cells[i][col]
    require(
      compact(line[col]) and box and all(abs(header[k] - box[k]) <= 0.1 for k in (0, 2)), "shifted_measured_column"
    )
    active.append((i, col))
  require(active and (not boundary or auxiliary), "missing_section_members")
  return active, boundary, auxiliary


def physical(doc, seq, labels):
  with pdfplumber.open(BytesIO(doc)) as book:
    page = book.pages[seq]
    require(not page.rotation and page.bbox[:2] == (0, 0), "page_orientation")
    tables = []
    for table in page.find_tables():
      rows = table.extract()
      if not rows or not labels.table.search(compact(" ".join(v or "" for v in rows[0]))):
        continue
      cells = [r.cells for r in table.rows]
      active, separator, aux = scope(rows, cells, labels)
      tables.append((rows, cells, active, separator, aux))
    require(len(tables) == 1, "one_named_table")
    rows, cells, active, separator, aux = tables[0]
    height = page.height
    width = page.width
  with pdfium.PdfDocument(doc) as pdf:
    other = pdf[seq]
    try:
      require(abs(other.get_height() - height) < 0.1 and abs(other.get_width() - width) < 0.1, "disjoint_page_systems")
      text = other.get_textpage()
      try:

        def confirm(i, col):
          rect = cells[i][col]
          x1, y1, x2, y2 = rect
          require(0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height, "invalid_cell_box")
          extracted = text.get_text_bounded(x1, height - y2, x2, height - y1)

          def norm(s):
            return re.sub(r"(?<=[A-Za-z])\x02(?=[A-Za-z])", "-", re.sub(r"\s", "", s))

          require(norm(extracted) == norm(rows[i][col]), "independent_cell_read")
          return dict(
            row=i + 1, column=col + 1, rect_mpt=[round(q * 1000) for q in rect], second=fingerprint(extracted)
          )

        claims = [confirm(*p) for p in active]
        boundary = confirm(*separator) if separator else None
        header = confirm(1, active[0][1])
      finally:
        text.close()
    finally:
      other.close()
  selected = [rows[i][c] for i, c in active]
  outside = [[s for j, s in enumerate(line) if s and (i, j) not in active] for i, line in enumerate(rows) if i >= 2]
  return (
    selected,
    outside,
    dict(
      page=seq + 1,
      table=fingerprint(rows),
      header=header,
      claims=claims,
      divider=boundary,
      auxiliary=[dict(row=i + 1, content=fingerprint(rows[i])) for i in aux],
    ),
  )
