"""Read selected meter values and grouping tags by two independent tabular readers."""

from __future__ import annotations
from array import array
from contextlib import closing
import csv
from dataclasses import dataclass
from datetime import datetime, date, time, timedelta
from decimal import ROUND_CEILING, localcontext, Context, Inexact, Rounded
from itertools import zip_longest
import re
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring
import numpy as np
import openpyxl
from python_calamine import CalamineWorkbook, CalamineError
import pyarrow as pa
import pyarrow.csv as ac
import pyarrow.parquet as pq

from record_paths import Outside, require, fingerprint
from signals import measurement, clean
from tabular import same, MAX_XML
from containers import SHEET

MAX_ROWS = 2_000_000
MAX_COLUMNS = 512
MAX_CHANNELS = 12
MAX_POINTS = 8_000_000
EPOCH = datetime(1970, 1, 1)
TIME = re.compile(r"(?:time(?: ?stamp)?|date[/ ]?time)(?: local| utc)?|(?:utc|local) time|time \[date/time\]")
WATT = re.compile(r"^(.*?)\s*(?:\(\s*(W|kW|MW)\s*\)|\[\s*(W|kW|MW)\s*\]|_(W|kW|MW))$")
INPUT = re.compile(
  r"(?:(?:overall|total|measured|actual|active) )?(?:(?:it|server|rack|system|facility|electric|electrical|load|node|gpu|input) )?power(?: (?:use|usage|consumption|draw|demand|(?:channel|ch) ?[1-9][0-9]?))?"
)
HEAT = re.compile(
  r"(?:(?:overall|total|measured|actual) )?(?:heat input|waste ?heat|heat load|cooling demand|thermal load)"
)
TAGS = {
  "case id",
  "run id",
  "channel id",
  "test id",
  "series id",
  "experiment id",
  "node",
  "sensor id",
  "device id",
  "case",
  "test",
  "experiment",
  "session",
  "session id",
  "mode",
  "condition",
  "condition id",
  "run",
  "profile id",
  "segment id",
  "batch id",
}
ISO = re.compile(r"[12][0-9]{3}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.0{1,9})?)?(?:Z|\+00:00)?")


@dataclass
class Series:
  name: str
  kind: str
  unit: str
  column: int
  time_column: int
  tag_columns: list
  seconds: np.ndarray
  values: np.ndarray
  groups: np.ndarray
  details: dict


def groups_present(path, kind):
  def known(h):
    return any(type(field) is str and clean(field) in TAGS for field in h)

  if kind == "text":
    with path.open("rb") as f:
      line = f.readline(65537)
    require(len(line) <= 65536, "header_budget")
    first = line.decode("utf-8-sig", "replace").strip("\r\n")
    return any(known(next(csv.reader([first], delimiter=c), [])) for c in (",", ";", "\t"))
  book_policy(path)
  with closing(openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False, keep_vba=False)) as wb:
    require(len(wb.sheetnames) <= 64, "worksheet_count")
    for ws in wb.worksheets:
      require((ws.max_column or 0) <= MAX_COLUMNS, "column_bound")
      # Do not let an understated Excel dimension hide grouping fields.
      h = next(ws.iter_rows(values_only=True, min_row=1, max_row=1, min_col=1, max_col=MAX_COLUMNS), ())
      if known(h):
        return True
  return False


def surface(header):
  require(1 < len(header) <= MAX_COLUMNS, "column_bound")
  clock = []
  meters = []
  tags = []
  seen = set()
  for j, field in enumerate(header):
    if type(field) is not str:
      continue
    role = clean(field)
    if TIME.fullmatch(role):
      clock.append(j)
      continue
    if role in TAGS:
      require(role not in seen, "duplicate_segment_label")
      tags.append(j)
      seen.add(role)
      continue
    m = WATT.fullmatch(field.strip())
    if not m:
      continue
    caption = clean(m[1])
    unit = m[2] or m[3] or m[4]
    if INPUT.fullmatch(caption):
      kind = "electrical_load"
    elif HEAT.fullmatch(caption):
      kind = "incident_heat"
    else:
      continue
    require(caption and caption not in seen and len(field) <= 160, "ambiguous_channel_name")
    seen.add(caption)
    meters.append((j, kind, unit, field.strip()))
  require(len(clock) == 1, "explicit_calendar_column")
  require(1 <= len(meters) <= MAX_CHANNELS, "unitful_power_column")
  require(len(tags) <= 4, "too_many_grouping_fields")
  return clock[0], meters, tags


def timestamp(raw):
  if type(raw) is date:
    raw = datetime.combine(raw, time.min)
  if type(raw) is str:
    text = raw.strip()
    require(ISO.fullmatch(text), "whole_second_iso_time")
    try:
      raw = datetime.fromisoformat(text)
    except ValueError as exc:
      raise Outside("invalid_calendar") from exc
  require(type(raw) is datetime and not raw.microsecond and 1990 <= raw.year < 2100, "unresolved_time_resolution")
  require(raw.tzinfo is None or raw.utcoffset() == timedelta(0), "non_utc_time_offset")
  delta = raw.replace(tzinfo=None) - EPOCH
  return delta.days * 86400 + delta.seconds, raw.tzinfo is not None


def selected(layout):
  clock, meters, tags = layout
  return [clock, *tags, *(j for j, _, _, _ in meters)]


def materialize(layout, rows, info):
  clock, meters, tags = layout
  points = [array("q") for _ in meters]
  seconds = array("q")
  cases = array("i")
  labels = {}
  zones = set()
  missing = [0] * len(meters)
  nonpositive = [0] * len(meters)
  context = Context(prec=256)
  context.traps[Inexact] = True
  context.traps[Rounded] = True
  with localcontext(context):
    for row in rows:
      require(len(seconds) < MAX_ROWS and (len(seconds) + 1) * len(meters) <= MAX_POINTS, "row_or_channel_bound")
      tick, utc = timestamp(row[0])
      zones.add(utc)
      key = tuple(row[1 : 1 + len(tags)])
      require(all(v is not None and len(str(v)) <= 80 for v in key), "unknown_session")
      idx = labels.setdefault(key, len(labels))
      require(len(labels) <= 10_000, "group_volume")
      seconds.append(tick)
      cases.append(idx)
      for j, ((_, _, unit, _), x) in enumerate(zip(meters, row[1 + len(tags) :], strict=True)):
        value = measurement(x, unit)
        if value is None:
          missing[j] += 1
        elif value <= 0:
          nonpositive[j] += 1
        points[j].append(0 if value is None or value <= 0 else int(value.to_integral_value(rounding=ROUND_CEILING)))
  require(seconds and len(zones) == 1, "inconsistent_time_reference")
  times = np.asarray(seconds, dtype=np.int64)
  groups = np.asarray(cases, dtype=np.int32)
  missing_tag = {i for tag, i in labels.items() if any(not str(u).strip() for u in tag)}
  output = []
  for j, (idx, kind, unit, name) in enumerate(meters):
    values = np.asarray(points[j], dtype=np.int64)
    if missing_tag:
      values[np.isin(groups, list(missing_tag))] = 0
    facts = dict(
      **info,
      utc=next(iter(zones)),
      case_ids=len(labels),
      group_registry=fingerprint([list(k) for k in labels]),
      missing_tag_rows=int(np.isin(groups, list(missing_tag)).sum()),
      nonpositive=nonpositive[j],
      missing=missing[j],
    )
    output.append(Series(name, kind, unit, idx, clock, tags, times, values, groups, facts))
  return output


def text(path):
  with path.open("rb") as f:
    line = f.readline(65537)
  require(0 < len(line) <= 65536 and b"\x00" not in line, "header_budget")
  first = line.decode("utf-8-sig").strip("\r\n")
  candidates = []
  for sep in (",", "\t", ";"):
    h = next(csv.reader([first], delimiter=sep), [])
    if len(h) > 1 and any(TIME.fullmatch(clean(v)) for v in h):
      candidates.append((sep, h))
  require(len(candidates) == 1, "explicit_calendar_column")
  sep, header = candidates[0]
  layout = surface(header)
  indices = selected(layout)
  keys = ["c" + str(i) for i in range(len(header))]
  choose = [keys[i] for i in indices]
  # Use synthetic column names, keeping the original order and independently checking every selected cell.
  with path.open("r", encoding="utf-8-sig", newline="") as f:
    values = csv.reader(f, delimiter=sep, strict=True)
    require(next(values, None) == header, "header_disagreement")
    options = ac.ReadOptions(column_names=keys, skip_rows=1, use_threads=False, block_size=2**20)
    conversion = ac.ConvertOptions(
      column_types={k: pa.string() for k in choose}, include_columns=choose, strings_can_be_null=False, check_utf8=True
    )

    def read():
      reader = ac.open_csv(
        path,
        read_options=options,
        parse_options=ac.ParseOptions(delimiter=sep, ignore_empty_lines=False),
        convert_options=conversion,
      )
      try:
        for batch in reader:
          for data in zip(*(col.to_pylist() for col in batch.columns), strict=True):
            yield data
      finally:
        reader.close()

    def rows():
      for row, other in zip_longest(values, read()):
        require(row is not None and other is not None and len(row) == len(header), "unequal_rows")
        require(tuple(row[i] for i in indices) == other, "arrow_csv_disagreement")
        yield other

    return materialize(layout, rows(), dict(readers=["csv", "arrow"], columns=len(header), header=fingerprint(header)))


def read_csv(path):
  try:
    return text(path)
  except (UnicodeError, pa.ArrowInvalid, pa.ArrowNotImplementedError, csv.Error) as exc:
    raise Outside("damaged_text_table") from exc


def book_policy(path):
  require(path.stat().st_size <= SHEET, "workbook_size_limit")
  with ZipFile(path) as z:
    items = z.infolist()
    names = {e.filename.casefold() for e in items}
    require(len(names) == len(items) <= 768 and sum(e.file_size for e in items) <= MAX_XML, "workbook_expansion")
    ignored = []
    for entry in items:
      name = entry.filename
      require(
        not entry.flag_bits & 1
        and entry.compress_type in (0, 8)
        and not any(p in (".", "..", "") for p in name.split("/"))
        and "\\" not in name,
        "workbook_archive_policy",
      )
      if re.fullmatch(r"xl/(?:printerSettings/printerSettings[0-9]+\.bin|media/image[0-9]+\.(?:png|jpe?g))", name):
        ignored.append(name)
        continue
      require(
        name.endswith((".xml", ".rels"))
        and not re.search("externalLinks|activeX|embeddings|macrosheets|vbaProject|xl/ctrlProps", name, re.I),
        "unsupported_workbook_object",
      )
      content = z.read(entry)
      if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        content = content.decode("utf-16").encode()
      require(not any(s in content for s in (b"\0", b"<!DOCTYPE", b"<!ENTITY")), "workbook_markup")
      if name.endswith(".rels"):
        require(
          not any(v.get("TargetMode", "").casefold() == "external" for v in fromstring(content)),
          "workbook_external_link",
        )
  return dict(omitted_parts=len(ignored), omitted_names=fingerprint(sorted(ignored)))


def workbook(path):
  audit = book_policy(path)
  outcome = []
  results = []
  try:
    with (
      CalamineWorkbook.from_path(path) as book,
      closing(
        openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False, keep_vba=False)
      ) as reference,
    ):
      require(
        len(book.sheet_names) <= 64 and book.sheet_names == reference.sheetnames, "worksheet_count_or_disagreement"
      )
      cells = 0
      for n, name in enumerate(book.sheet_names, 1):
        info = dict(sheet=n, title=fingerprint(name))
        outcome.append(info)
        sheet = book.get_sheet_by_name(name)
        tab = reference[name]
        cells += sheet.height * sheet.width
        require(cells <= 4000000 and sheet.width <= MAX_COLUMNS and sheet.height <= MAX_ROWS, "worksheet_extent")
        try:
          require(
            sheet.height >= 2 and tab.sheet_state == "visible" and sheet.start == (0, 0), "offset_or_hidden_worksheet"
          )
          data = sheet.to_python()
          layout = surface(data[0])
          indices = selected(layout)

          def rows():
            control = tab.iter_rows(values_only=True, min_row=1, max_row=len(data), min_col=1, max_col=len(data[0]))
            initial = next(control, None)
            require(
              initial is not None and all(same(a, b) for a, b in zip(data[0], initial, strict=True)),
              "worksheet_header_disagreement",
            )
            for x, y in zip(data[1:], control, strict=True):
              require(all(same(x[i], y[i]) for i in indices), "observed_cell_disagreement")
              require(
                not any((x[i] in ("", None) and y[i] in openpyxl.cell.cell.ERROR_CODES) for i in indices),
                "erroneous_reading",
              )
              yield tuple(x[i] for i in indices)

          streams = materialize(
            layout,
            rows(),
            dict(readers=["calamine", "openpyxl"], sheet=n, title=fingerprint(name), columns=len(data[0])),
          )
          results.extend(streams)
          info["channels"] = len(streams)
        except Outside as e:
          info["blocker"] = str(e)
  except (CalamineError, UnicodeError, openpyxl.utils.exceptions.InvalidFileException) as e:
    raise Outside("malformed_workbook") from e
  audit["sheets"] = outcome
  return results, audit


def schema(path):
  # A grouping key in the directory name is not a calibrated unit or measurement definition.
  file = pq.ParquetFile(path, thrift_string_size_limit=1024**2, thrift_container_size_limit=100000)
  try:
    fields = file.schema_arrow.names
    require(len(fields) <= 512, "parquet_field_limit")
    return dict(
      columns=len(fields),
      rows=file.metadata.num_rows,
      schema=fingerprint(fields),
      unit_labels=sum(bool(WATT.fullmatch(n)) for n in fields),
    )
  finally:
    file.close()
