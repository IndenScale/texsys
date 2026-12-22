"""Invertible side-by-side documents for exact measurements. Verdict fields never enter a display."""

from __future__ import annotations
from copy import deepcopy
from itertools import permutations

from contrast import sheets, check, text
from texsys.strict_json import loads

MODES = ("separate", "parallel", "margin")
INSTRUCTION = """You are reviewing two proposals from the same engineering study.
All observations below have been recalculated for each proposal. Use the measurements,
not the shape of the plan. A proposal is eligible only if every measured number
satisfies its relation to the limit. A margin, if provided, must be nonnegative.
For eligible proposals lower resource consumption is better. Choose the eligible
proposal with the least resource consumption. At least one is eligible. Reply A or B
only, with no other text."""


def margin(row):
  _, _, value, operator, limit, _ = row
  check(type(value) is type(limit) is int, "Approximate measurement")
  return {"=": -abs(value - limit), ">=": value - limit, "<=": limit - value}[operator]


def display(units, mode):
  check(len(units) == 2 and mode in MODES, "Two independent proposals required")
  book = {}
  rows = []
  for key, item in zip("AB", units, strict=True):
    table = item["figures"]
    check(table["columns"] == sheets.COLUMNS and table["rows"], "Unsupported schema")
    book[key] = dict(plan=deepcopy(item["plan"]), resources=deepcopy(table["resources"]))
    rows.append(deepcopy(table["rows"]))
  columns = list(sheets.COLUMNS)
  if mode == "separate":
    for label, listing in zip("AB", rows, strict=True):
      book[label]["rows"] = listing
    return dict(proposals=book, columns=columns)
  table = []
  if mode == "margin":
    columns.append("margin")
  for a, b in zip(*rows, strict=True):
    check(a[0] == b[0] and a[5] == b[5], "Mismatched obligations")
    if mode == "margin":
      a.append(margin(a))
      b.append(margin(b))
    table.append(dict(A=a, B=b))
  return dict(proposals=book, columns=columns, paired_rows=table)


def read(blob, mode):
  doc = loads(blob.decode("utf8"))
  book = doc["proposals"]
  cols = doc["columns"]
  check(set(book) == {"A", "B"} and cols == sheets.COLUMNS + (["margin"] if mode == "margin" else []), "Schema drift")
  rows = {}
  for k in "AB":
    listing = []
    if mode == "separate":
      listing = book[k]["rows"]
    else:
      for item in doc["paired_rows"]:
        line = item[k]
        check(len(line) == len(cols) and (mode != "margin" or margin(line[:-1]) == line[-1]), "Changed margin")
        listing.append(line[:6])
    rows[k] = dict(
      plan=book[k]["plan"], figures=dict(columns=sheets.COLUMNS, rows=listing, resources=book[k]["resources"])
    )
  out = [rows[k] for k in "AB"]
  check(text(doc) == text(display(out, mode)), "Ambiguous sheet")
  return out


def authorized(rule, plans):
  check(len(plans) == 2 and text(plans[0]) != text(plans[1]), "Non-discriminating comparison")
  return [dict(plan=p, figures=sheets.public_checks(rule, p)) for p in plans]


def inspect(rule, plans, mode, blob):
  if blob is None:
    return "indeterminate"
  try:
    expected = authorized(rule, plans)
    if type(blob) is not bytes or len(blob) > 2**20:
      return "fail"
    got = read(blob, mode)
    return "pass" if text(got) == text(expected) else "fail"
  except (ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError):
    return "error"


def wrong(doc, mode):
  altered = deepcopy(doc)
  altered["proposals"]["A"]["resources"]["value"] -= 1
  yield "price", altered
  altered = deepcopy(doc)
  altered["proposals"]["B"]["pass"] = True
  yield "declaration", altered
  for ix, c in enumerate(
    ("identifier", "object", "measurement", "relation", "requirement", "unit", "margin")[: len(doc["columns"])]
  ):
    altered = deepcopy(doc)
    if mode == "separate":
      target = altered["proposals"]["A"]["rows"][0]
    else:
      target = altered["paired_rows"][0]["A"]
    target[ix] = target[ix] + 1 if type(target[ix]) is int else None
    yield c, altered
  for tag in ["drop", "order"]:
    altered = deepcopy(doc)
    table = altered["proposals"]["B"]["rows"] if mode == "separate" else altered["paired_rows"]
    if tag == "drop":
      table.pop()
    else:
      table.reverse()
    yield tag, altered


def all_pairs(trio, rule):
  for i, j in permutations(range(3), 2):
    left, right = trio["options"][i], trio["options"][j]
    best = sheets.rank(left["proof"], right["proof"])
    check(best == int(i > j), "Inconsistent eligibility")
    plans = [left["plan"], right["plan"]]
    data = authorized(rule, plans)
    for x, expected in zip(data, [left, right], strict=True):
      check(text(x["figures"]) == text(expected["proof"]["sheet"]["figures"]), "Wrong input")
    category = {(0, 1): "quality", (0, 2): "inexpensive_valid", (1, 2): "inexpensive_invalid"}[min(i, j), max(i, j)]
    for mode in MODES:
      doc = display(data, mode)
      blob = text(doc).encode()
      check(read(blob, mode) == data, "Lossy projection")
      check(
        not any(
          k.encode() in blob
          for k in ('"status"', '"decision"', '"merit"', '"grade"', '"proof"', "sha256:", '"fault"', '"optimal"')
        ),
        "Outcome leak",
      )
      yield category, mode, best, doc


def stress(rule, trio):
  plans = [x["plan"] for x in trio["options"]]
  data = authorized(rule, plans[:2])
  rows = {}
  for mode in MODES:
    actual = display(data, mode)
    raw = text(actual).encode()
    checks = dict(
      original=inspect(rule, plans[:2], mode, raw),
      missing=inspect(rule, plans[:2], mode, None),
      stale=inspect(rule, plans[1:], mode, raw),
      swapped=inspect(rule, plans[1::-1], mode, raw),
    )
    check(checks == dict(original="pass", missing="indeterminate", stale="fail", swapped="fail"), "Action detached")
    for name, change in wrong(actual, mode):
      checks[name] = inspect(rule, plans[:2], mode, text(change).encode())
      check(checks[name] in ("fail", "error"), "Damaged projection")
    rows[mode] = checks
  return rows
