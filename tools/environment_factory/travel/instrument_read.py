"""Read explicit force-displacement pairs. Never execute a workbook or adopt a graph's chosen peak."""

from __future__ import annotations
import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext, Inexact
from io import BytesIO, StringIO
from zipfile import ZipFile, BadZipFile
import re
import stat
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
import numpy as np
import pyarrow as pa
import pyarrow.csv as arrow_csv
from python_calamine import CalamineWorkbook, CalamineError
from travel_paths import Outside, require, digest

ROWS = 250000
LENGTH = 10 * 1024**2
LIMIT = 80 * 1024**2
DECIMAL = re.compile(r"[+-]?\d{1,8}(?:\.\d{1,9})?")
TYPE = "application/vnd.oasis.opendocument.spreadsheet"
SPACE = "urn:oasis:names:tc:opendocument:xmlns:"
T = "{" + SPACE + "table:1.0}"
OFFICE = "{" + SPACE + "office:1.0}"
P = "{" + SPACE + "text:1.0}"


@dataclass(frozen=True)
class Sweep:
  positions: np.ndarray
  forces: np.ndarray
  trace: dict


def exact(v, scale):
  value = str(v)
  require(len(value) <= 20 and DECIMAL.fullmatch(value), "non_decimal_sample")
  out = Decimal(value) * scale
  require(out == out.to_integral_value() and abs(out) <= 10**8, "precision_or_range")
  return int(out)


def checksum(x, f):
  return digest(np.column_stack([x, f]).astype("<i8").tobytes())


def sweep(x, f, attrs):
  require(100 <= len(x) == len(f) <= ROWS, "cycle_length")
  positions = np.array(x, dtype=np.int64)
  forces = np.array(f, dtype=np.int64)
  return Sweep(positions, forces, dict(**attrs, samples=len(x), raw_pairs=checksum(positions, forces)))


def parse_native(data):
  rows = list(csv.reader(StringIO(data, newline=""), strict=True))
  require(10 < len(rows) <= ROWS + 50 and all(0 < len(z) <= 20 for z in rows), "sample_frame")
  require(all(len(c) <= 180 for line in rows for c in line), "sample_cell")
  if rows[0][0].strip() == "Maximum":
    require(
      [v[0] for v in rows[:5]] == ["Maximum", "Minimum", "Average", "Data Quantity", "Number of NG"]
      and all(len(v) >= 2 for v in rows[:5]),
      "summary_rows",
    )
    require(
      rows[5][:9] == ["No.", "Force", "Unit", "Displacement", "Unit", "Judge", "Position", "Time", "Date"]
      and not any(rows[5][9:]),
      "physical_fields",
    )
    require(rows[4][1] == "0", "flagged_sequence")
    lo = exact(rows[1][1], 1000)
    hi = exact(rows[0][1], 1000)
    count = exact(rows[3][1], 1)
    fields = rows[6:]
    require(
      all(
        len(line) == len(rows[5])
        and line[0] == str(i)
        and line[2] == "gf"
        and line[4] == "mm"
        and line[5] == "OK"
        and not any(line[9:])
        for i, line in enumerate(fields, 1)
      ),
      "sequence_or_unit",
    )
    mode = "numbered"
    offsets = (3, 1)
    n = 6
  elif rows[0][0].startswith("MAX FORCE = "):
    meta = {}
    for i, row in enumerate(rows):
      if " = " not in row[0]:
        break
      key, val = row[0].split(" = ", 1)
      require(key not in meta and len(row) == 2 and len(meta) < 36, "duplicate_header")
      meta[key] = (val, row[1])
    require(meta.get("UNIT") == ("gf", "mm") and {"MAX FORCE", "MIN FORCE", "DATA COUNT"} <= set(meta), "unbound_axes")
    lo = exact(meta["MIN FORCE"][0], 1000)
    hi = exact(meta["MAX FORCE"][0], 1000)
    count = exact(meta["DATA COUNT"][0], 1)
    fields = rows[len(meta) :]
    require(all(len(line) == 2 for line in fields), "wrong_axes")
    mode = "paired"
    offsets = (1, 0)
    n = len(meta)
  else:
    raise Outside("no_force_cycle")
  require(count == len(fields) and 100 <= count <= ROWS, "declared_count")
  require(len(data.splitlines()) == n + count, "multiline_table")
  names = [str(i) for i in range(len(fields[0]))]
  table = arrow_csv.read_csv(
    pa.BufferReader(data.encode("utf-8")),
    read_options=arrow_csv.ReadOptions(skip_rows=n, column_names=names, use_threads=False),
    convert_options=arrow_csv.ConvertOptions(
      column_types={key: pa.string() for key in names}, strings_can_be_null=False
    ),
  )
  require(table.num_rows == count and table.num_columns == len(names), "reader_shape")
  for j in range(len(names)):
    require(table.column(j).to_pylist() == [row[j] for row in fields], "reader_disagreement")
  x = [exact(v[offsets[0]], 1000) for v in fields]
  y = [exact(v[offsets[1]], 1000) for v in fields]
  require(max(y) == hi and min(y) == lo, "declared_extrema")
  if mode == "paired":
    for field, bound in [("MAX FORCE", hi), ("MIN FORCE", lo)]:
      at = exact(meta[field][1], 1000)
      require(any(a == at and b == bound for a, b in zip(x, y, strict=True)), "contradictory_peak_location")
  else:
    for rec, bound in zip(rows[:2], [hi, lo], strict=True):
      require(rec[2] == "@" and re.fullmatch(r"No\.\d{1,8}", rec[3]), "invalid_peak_tag")
      index = int(rec[3][3:]) - 1
      require(0 <= index < count and y[index] == bound, "contradictory_peak_index")
  return sweep(x, y, dict(schema=mode, force="gf", axis="mm", columns=list(offsets), first=n))


def xml_rows(content):
  node = ET.fromstring(content, forbid_dtd=True)
  require(
    not any(str(el.tag).endswith(("}script", "}scripts", "}event-listeners")) and len(el) > 0 for el in node.iter()),
    "active_sheet",
  )
  sheets = node.findall("./" + OFFICE + "body/" + OFFICE + "spreadsheet/" + T + "table")
  require(len(sheets) == 1, "ambiguous_tables")
  rows = sheets[0].findall(T + "table-row")
  require(len(rows) == sum(1 for _ in sheets[0].iter(T + "table-row")) and 1 <= len(rows) <= 20000, "complex_rows")
  out = []
  logical_end = 0
  blank_tail = False
  for row in rows:
    cells = []
    for c in row:
      if c.tag not in {T + "table-cell", T + "covered-table-cell"}:
        continue
      count = int(c.get(T + "number-columns-repeated", "1"))
      require(1 <= count <= 16384, "sheet_column_count")
      typ = c.get(OFFICE + "value-type")
      if typ is None and not c.get(T + "formula") and not len(c):
        value = ""
      elif typ == "float":
        value = c.get(OFFICE + "value")
      else:
        value = " ".join("".join(q.itertext()) for q in c.findall(P + "p"))
      raw = (value, typ, c.get(T + "formula") is not None)
      if len(cells) + count > 96:
        require(raw == ("", None, False), "sheet_column_limit")
        count = max(0, 96 - len(cells))
      cells.extend([raw] * count)
    repeat = int(row.get(T + "number-rows-repeated", "1"))
    require(1 <= repeat <= 1048576, "invalid_sheet_repeat")
    logical_end += repeat
    require(logical_end <= 1048576, "worksheet_extent")
    if blank_tail or logical_end > 20000:
      require(all(c == ("", None, False) for c in cells), "oversized_table")
      blank_tail = True
      continue
    out.extend([cells] * repeat)
  return out


def ods(blob, book):
  require(book.read("mimetype").decode("ascii") == TYPE and "content.xml" in book.namelist(), "untyped_sheet")
  raw = xml_rows(book.read("content.xml"))

  def field(t):
    return " ".join(str(t).strip().lower().split())

  matches = []
  for i, row in enumerate(raw[:6]):
    for j in range(len(row) - 1):
      a, b = row[j : j + 2]
      if (field(a[0]), field(b[0])) in {("raw x (microns)", "raw force (gf)"), ("x (microns)", "force (gf)")}:
        require(a[1] == b[1] == "string" and not a[2] and not b[2], "calculated_header")
        matches.append((i, j))
  require(matches, "no_physical_pair")
  require(
    len({j for i, j in matches}) == 1 and len(matches) <= 2 and matches[-1][0] - matches[0][0] < 2,
    "ambiguous_measurement",
  )
  start, column = max(matches)
  with CalamineWorkbook.from_filelike(BytesIO(blob)) as workbook:
    require(len(workbook.sheet_names) == 1, "sheet_count")
    sheet = workbook.get_sheet_by_index(0)
    require(sheet.height <= 20000 and sheet.width <= 96 and sheet.end[0] < 20000 and sheet.end[1] < 96, "sheet_limit")
    compare = sheet.to_python(skip_empty_area=False)
    require(
      field(compare[start][column]) == field(raw[start][column][0])
      and field(compare[start][column + 1]) == field(raw[start][column + 1][0]),
      "sheet_header_mismatch",
    )
  x = []
  f = []
  done = False
  for idx, row in enumerate(raw[start + 1 :], start + 1):
    a, b = (
      (row + [("", None, False)] * 2)[column : column + 2]
      if len(row) >= column
      else (("", None, False), ("", None, False))
    )
    if a == b == ("", None, False):
      done = True
      continue
    require(not done and all(c[1] == "float" and not c[2] for c in (a, b)), "incomplete_or_calculated_column")
    u, v = exact(a[0], 1), exact(b[0], 1000)
    require(
      idx < len(compare)
      and column + 1 < len(compare[idx])
      and exact(compare[idx][column], 1) == u
      and exact(compare[idx][column + 1], 1000) == v,
      "spreadsheet_disagreement",
    )
    x.append(u)
    f.append(v)
  require(
    all(not any(c != "" for c in line[column : column + 2]) for line in compare[start + len(x) + 1 :]), "extra_rows"
  )
  return sweep(x, f, dict(schema="ods", force="gf", axis="microns", columns=[column, column + 1], first=start + 1))


def spreadsheet(blob):
  with ZipFile(BytesIO(blob)) as data:
    names = set()
    size = 0
    entries = data.infolist()
    require(0 < len(entries) <= 400, "workbook_limit")
    for r in entries:
      name = r.filename.casefold().rstrip("/")
      require(
        name
        and name not in names
        and not name.startswith("/")
        and not set(name.split("/")).intersection({"..", ".", ""})
        and "\\" not in name,
        "ambiguous_archive",
      )
      require(
        not r.flag_bits & 1
        and r.compress_type in (0, 8)
        and stat.S_IFMT(r.external_attr >> 16) in (0, stat.S_IFDIR, stat.S_IFREG),
        "workbook_special",
      )
      names.add(name)
      size += r.file_size
      require(size <= LIMIT and r.file_size <= 32 * 1024**2, "workbook_budget")
    require("xl/workbook.xml" not in names, "derived_workbook_out_of_scope")
    require(
      not any(t.startswith(("basic/", "scripts/", "macros/")) for t in names),
      "active_workbook",
    )
    require("mimetype" in names, "unknown_sheet")
    return ods(blob, data)


def read(blob):
  require(0 < len(blob) <= LENGTH, "force_input_budget")
  try:
    with localcontext() as ctx:
      ctx.prec = 48
      ctx.traps[Inexact] = True
      if blob.startswith(b"PK\x03\x04"):
        return spreadsheet(blob)
      require(b"\0" not in blob and blob.count(b"\n") <= ROWS + 50, "text_budget")
      return parse_native(blob.decode("utf-8-sig"))
  except Outside:
    raise
  except (
    UnicodeError,
    ValueError,
    InvalidOperation,
    Inexact,
    IndexError,
    KeyError,
    BadZipFile,
    DefusedXmlException,
    ET.ParseError,
    CalamineError,
    pa.ArrowInvalid,
    csv.Error,
    RuntimeError,
    OverflowError,
  ) as exc:
    raise Outside("unreadable_force_data") from exc
