"""Dual decode passive row registers, partition by linked organisations, and preserve source coordinates."""

from __future__ import annotations

from collections import defaultdict
from io import BytesIO
from math import isfinite
from pathlib import Path, PurePosixPath
from zipfile import ZipFile
from unicodedata import normalize
import re
import sys

import openpyxl
from python_calamine import CalamineWorkbook
from defusedxml.ElementTree import fromstring

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "time_series")]
import series_paths as lib  # noqa:E402
import tabular  # noqa:E402
from series_paths import file_sha, digest, fingerprint, require, check  # noqa:E402

FIELDS = {
  "Name": "name",
  "Owner": "owner",
  "Operator": "operator",
  "Size Class": "size",
  "Postal Code": "postcode",
  "Surface Area (m²)": "area_m2",
  "Connected Load IT (kW)": "it_kw",
  "Connected Load Non-Redundant (kW)": "facility_kw",
  "Incoming Traffic": "incoming",
  "Outgoing Traffic": "outgoing",
  "Incoming Bandwidth": "in_band",
  "Outgoing Bandwidth": "out_band",
  "Total Consumption (kWh)": "energy_kwh",
  "REF": "ref",
  "PUE": "pue",
  "ERF": "erf",
  "Cooling Efficiency Ratio": "cooling_ratio",
  "WUE": "wue",
  "Waste Heat Released (kWh)": "released_kwh",
  "Waste Heat Reused (kWh)": "reused_kwh",
  "Avg Waste Heat Temp in °C": "heat_c",
}
IDENTITY = ("name", "operator", "owner", "postcode")
SALT = "texsys/annual/28/"
STAGES = ("dev", "first", "second")
MISSING = {"", "-", "k.a.", "na", "n/a", "unknown", "none", "unbekannt", "null"}


def passive(raw):
  require(0 < len(raw) <= 8 * 1024**2, "workbook_size")
  with ZipFile(BytesIO(raw)) as source:
    items = source.infolist()
    names = {i.filename for i in items}
    require(len(names) == len(items) <= 100 and sum(i.file_size for i in items) < 32 * 1024**2, "workbook_budget")
    require({"xl/workbook.xml", "[Content_Types].xml"} <= names, "not_ooxml")
    for item in items:
      member = PurePosixPath(item.filename)
      require(
        member.is_relative_to(".")
        and ".." not in member.parts
        and "\\" not in item.filename
        and item.compress_type in (0, 8)
        and not item.flag_bits & 1
        and item.filename.endswith((".xml", ".rels"))
        and not re.search(
          r"externalLinks|activeX|embeddings|macrosheets|vbaProject|queryTables|connections", item.filename, re.I
        ),
        "active_workbook",
      )
      doc = fromstring(source.read(item), forbid_dtd=True)
      for e in doc.iter():
        name = e.tag.rsplit("}", 1)[-1]
        require(
          name not in {"f", "mergeCell", "hyperlink", "drawing", "oleObject", "pivotTable", "tablePart"}
          and e.get("TargetMode", "").lower() != "external"
          and e.get("hidden", "0").lower() in {"0", "false"},
          "non_literal_or_hidden",
        )
        if name == "c":
          require(e.get("t", "n") in {"s", "str", "inlineStr", "n"}, "not_plain_data")


def cell(value):
  if value is None or type(value) is str:
    if value is None or not value.strip():
      return None
    require(len(value) <= 1000, "oversized_label")
    return value
  require(type(value) in {int, float} and isfinite(value) and abs(value) <= 2**53 - 1, "unsafe_number")
  return int(value) if int(value) == value else value


def decode(raw):
  passive(raw)
  with CalamineWorkbook.from_filelike(BytesIO(raw)) as other:
    require(len(other.sheet_names) == 1, "multi_sheet")
    tab = other.get_sheet_by_index(0)
    require(
      tab.start == (0, 0) and 2 <= tab.height <= 10000 and tab.width <= 128 and tab.width * tab.height <= 200000,
      "outside_register",
    )
    right = tab.to_python(skip_empty_area=False)
    title = other.sheet_names[0]
  doc = openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False, keep_vba=False)
  try:
    require(doc.sheetnames == [title] and doc[title].sheet_state == "visible", "sheet_identity")
    ws = doc[title]
    require((ws.max_row or tab.height) == len(right) and (ws.max_column or len(right[0])) == len(right[0]), "extent")
    left = list(ws.values)
  finally:
    doc.close()
  require(len(left) == len(right), "shape_disagreement")
  rows = []
  deviations = 0
  for a, b in zip(left, right, strict=True):
    require(len(a) == len(b) == len(right[0]), "width_disagreement")
    line = []
    for x, y in zip(a, b, strict=True):
      p, q = cell(x), cell(y)
      require(tabular.same(p, q) and type(p) is type(q) and p == q, "reader_disagreement")
      deviations += int(p != q)
      line.append(p)
    rows.append(line)
  header = rows[0]
  require(
    all(type(label) is str and label.strip() for label in header) and len(header) == len(set(header)),
    "ambiguous_header",
  )
  meta = dict(
    title=title,
    labels=header,
    readers=["openpyxl", "calamine"],
    cells=len(rows) * len(header),
    numeric_variations=deviations,
  )
  return meta, rows[1:]


def fold(value):
  if type(value) is not str or value.strip().casefold() in MISSING:
    return ""
  return "".join(c for c in normalize("NFKC", value).casefold() if c.isalnum())


def group_names(row):
  names = [fold(row[k]) for k in ["owner", "operator"]]
  people = sorted({fingerprint(["organisation", z]) for z in names if z})
  actors = set(people)
  code = row["postcode"]
  code = fold(code) if type(code) is str else str(code).zfill(5) if type(code) is int else ""
  title = fold(row["name"])
  if code and title:
    actors.add(fingerprint(["place", code, title]))
  return people, actors


def connected(rows):
  first = {}
  parent = {k: k for k in rows}

  def root(k):
    while parent[k] != k:
      parent[k] = parent[parent[k]]
      k = parent[k]
    return k

  for key, row in rows.items():
    _, actors = group_names(row)
    for a in actors:
      b = first.setdefault(a, key)
      left, right = root(key), root(b)
      parent[max(left, right)] = min(left, right)
  sets = defaultdict(list)
  for key in sorted(rows):
    sets[root(key)].append(key)
  return list(sets.values())


def enrollment(rows):
  records = {}
  for links in connected(rows):
    members = {k: group_names(rows[k])[0] for k in links}
    authors = sorted({p for v in members.values() for p in v})
    signature = fingerprint(authors if authors else ["unavailable", links])
    digit = int(digest((SALT + signature).encode())[7:9], 16)
    stage = "dev" if not all(members.values()) or digit < 128 else ("first" if digit < 192 else "second")
    for k in links:
      records[str(k)] = dict(
        component=signature, member=fingerprint(rows[k]), part=stage, known=bool(members[k]), actors=members[k]
      )
  return records


def read(raw):
  meta, cells = decode(raw)
  require(set(meta["labels"]) == FIELDS.keys(), "missing_or_unknown_columns")
  positions = {FIELDS[title]: openpyxl.utils.get_column_letter(i) for i, title in enumerate(meta["labels"], 1)}
  data = {i: {FIELDS[k]: x for k, x in zip(meta["labels"], line, strict=True)} for i, line in enumerate(cells, 2)}
  roster = enrollment(data)
  counts = {}
  seen = set()
  for part in STAGES:
    items = [x for x in roster.values() if x["part"] == part]
    actors = {p for q in items for p in q["actors"]}
    check(not actors & seen, "Related parties in multiple batches")
    seen.update(actors)
    counts[part] = dict(
      records=len(items),
      known=sum(x["known"] for x in items),
      actors=len(actors),
      components=len({r["component"] for r in items}),
      unique=len({r["member"] for r in items}),
    )
  result = dict(
    format="texsys.annual.source/1",
    raw=digest(raw),
    info=meta,
    layout=positions,
    roster=roster,
    counts=counts,
    source=file_sha(Path(__file__)),
    readers=dict(base=file_sha(Path(tabular.__file__)), lock=file_sha(lib.HOME / "uv.lock")),
  )
  return result, data


def verify(path, stamp):
  manifest, records = read(path.read_bytes())
  check(fingerprint(manifest) == stamp, "Updated source or extraction")
  return manifest, records
