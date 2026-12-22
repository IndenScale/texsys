"""Read only tabular snapshots, cross-checking all cached values. No workbook code is executed."""

from __future__ import annotations
from collections import Counter
from io import BytesIO, StringIO
import csv
from datetime import date, datetime, time
from math import isclose
from pathlib import PurePosixPath
from zipfile import ZipFile, BadZipFile
import re

import pyarrow as pa
import pyarrow.csv as arrow_csv
import openpyxl
from python_calamine import CalamineWorkbook, CalamineError
from series_paths import Outside, require, fingerprint

SHEET_CELLS = 2_000_000
MAX_ROWS = 250_000
MAX_COLUMNS = 192
MAX_XML = 180 * 1024**2
CLOCK = re.compile(r"date[\s_/-]*time|time(?:\s*stamp)?|utc[\s_]*time", re.I)


def timefields(header):
  return [i for i, c in enumerate(header) if type(c) is str and CLOCK.fullmatch(c.strip())]


def regular_rows(rows):
  require(1 <= len(rows) <= MAX_ROWS, "row_count_limit")
  n = len(rows[0])
  require(2 <= n <= MAX_COLUMNS and len(rows) * n <= SHEET_CELLS, "column_or_cell_limit")
  require(all(len(row) == n for row in rows), "varying_columns")
  require(all(isinstance(v, str) and 0 < len(v.strip()) <= 256 for v in rows[0]), "header")
  require(len(timefields(rows[0])) == 1, "time_column")


def text_rows(raw):
  require(b"\0" not in raw and raw.count(b"\n") <= MAX_ROWS, "binary_or_line_limit")
  try:
    text = raw.decode("utf-8-sig")
    first = text.split("\n", 1)[0].rstrip("\r")
    require(0 < len(first) <= 5000, "no_bounded_header")
    choices = []
    for delimiter in (",", ";", "\t"):
      head = next(csv.reader([first], delimiter=delimiter, strict=False), [])
      if 2 <= len(head) <= MAX_COLUMNS and timefields(head):
        choices.append(delimiter)
    require(len(choices) == 1, "time_or_delimiter")
    sep = choices[0]
    rows = []
    cells = 0
    for row in csv.reader(StringIO(text, newline=""), delimiter=sep, strict=True):
      cells += len(row)
      require(cells <= SHEET_CELLS and len(row) <= MAX_COLUMNS and len(rows) < MAX_ROWS, "cell_or_row_limit")
      rows.append(row)
    regular_rows(rows)
    names = ["c" + str(i) for i in range(len(rows[0]))]
    table = arrow_csv.read_csv(
      pa.py_buffer(text.encode()),
      read_options=arrow_csv.ReadOptions(use_threads=False, column_names=names),
      parse_options=arrow_csv.ParseOptions(delimiter=sep, ignore_empty_lines=False),
      convert_options=arrow_csv.ConvertOptions(column_types={k: pa.string() for k in names}, strings_can_be_null=False),
    )
    require(
      table.num_rows == len(rows)
      and all(table.column(i).to_pylist() == [r[i] for r in rows] for i in range(len(names))),
      "tabular_reader_disagreement",
    )
    return rows, dict(format="utf8", delimiter=sep, readers=["csv", "arrow"], checked_cells=cells)
  except (UnicodeError, csv.Error, pa.ArrowInvalid, pa.ArrowNotImplementedError) as e:
    raise Outside("unrecognized_text_table") from e


def calendar(v):
  return datetime.combine(v, time.min) if type(v) is date else v


def same(a, b):
  if type(a) in (date, datetime) and type(b) in (date, datetime):
    return abs((calendar(a) - calendar(b)).total_seconds()) <= 0.0011
  if type(a) in (int, float) and type(b) in (int, float):
    return isclose(a, b, rel_tol=1e-13, abs_tol=1e-12)
  if b is None:
    return a in ("", None)
  return type(a) is type(b) and a == b


def spreadsheet(raw):
  try:
    with ZipFile(BytesIO(raw)) as z:
      items = z.infolist()
      names = {i.filename for i in items}
      require("xl/workbook.xml" in names and "[Content_Types].xml" in names, "unknown_archive")
      require(len(names) == len(items) <= 512 and sum(i.file_size for i in items) <= MAX_XML, "package_budget")
      require(
        all(
          i.compress_type in (0, 8)
          and not i.flag_bits & 1
          and not i.filename.startswith("/")
          and ".." not in PurePosixPath(i.filename).parts
          and i.filename.endswith((".xml", ".rels"))
          and not re.search("externalLinks|activeX|embeddings|macrosheets|vbaProject", i.filename, re.I)
          for i in items
        ),
        "active_or_unsupported_workbook",
      )
      for entry in items:
        doc = z.read(entry)
        if doc.startswith((b"\xff\xfe", b"\xfe\xff")):
          doc = doc.decode("utf-16").encode()
        require(b"\0" not in doc and b"<!DOCTYPE" not in doc and b"<!ENTITY" not in doc, "unsupported_xml")
        if entry.filename.endswith(".rels"):
          require(not re.search(rb'TargetMode\s*=\s*["\x27]External', doc, re.I), "external_link")
    with CalamineWorkbook.from_filelike(BytesIO(raw)) as book:
      eligible = []
      budget = 0
      for name in book.sheet_names:
        sheet = book.get_sheet_by_name(name)
        budget += sheet.height * sheet.width
        require(
          budget <= SHEET_CELLS
          and sheet.height <= MAX_ROWS
          and sheet.width <= MAX_COLUMNS
          and (not sheet.end or (sheet.end[0] <= MAX_ROWS and sheet.end[1] <= MAX_COLUMNS)),
          "workbook_bounds",
        )
        if not sheet.height:
          continue
        table = sheet.to_python()
        if timefields(table[0]):
          require(sheet.start == (0, 0), "offset_worksheet")
          eligible.append((name, table))
      require(len(eligible) == 1, "unique_worksheet")
      name, rows = eligible[0]
    regular_rows(rows)
    # The published, cached snapshot is the observation, never the result of executing a spreadsheet.
    doc = openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False, keep_vba=False)
    try:
      tab = doc[name]
      require(
        tab.sheet_state == "visible" and (tab.max_row or 0) <= MAX_ROWS and (tab.max_column or 0) <= MAX_COLUMNS,
        "worksheet_visibility_or_limit",
      )
      checked = 0
      errors = Counter()
      locations = []
      # Ignore padded empty cells in the worksheet dimension, never additional values.
      for i, row in enumerate(tab.iter_rows(values_only=True)):
        if i >= len(rows):
          require(all(v is None for v in row), "worksheet_rows")
          continue
        require(len(row) >= len(rows[i]) and all(v is None for v in row[len(rows[i]) :]), "worksheet_columns")
        for j, (a, b) in enumerate(zip(rows[i], row)):
          if i > 0 and a in ("", None) and b in openpyxl.cell.cell.ERROR_CODES:
            rows[i][j] = None
            errors[(j, b)] += 1
            require(len(locations) < 20000, "masked_error_limit")
            locations.append([i + 1, j + 1, b])
          else:
            require(same(a, b), "worksheet_reader_disagreement")
        checked += len(rows[i])
      require(checked == len(rows) * len(rows[0]), "worksheet_length")
    finally:
      doc.close()
    return rows, dict(
      format="ooxml_cached",
      sheet_fingerprint=fingerprint(name),
      masked_errors=[[j, k, n] for (j, k), n in sorted(errors.items())],
      invalid_cells=locations,
      readers=["calamine", "openpyxl"],
      checked_cells=checked,
    )
  except (BadZipFile, CalamineError, openpyxl.utils.exceptions.InvalidFileException, UnicodeError) as e:
    raise Outside("unrecognized_workbook") from e


def table(raw):
  require(0 < len(raw) <= 64 * 1024**2, "source_byte_limit")
  return spreadsheet(raw) if raw.startswith(b"PK\x03\x04") else text_rows(raw)
