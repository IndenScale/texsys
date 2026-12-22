"""Adversarial tests of delivery equivalence. A faithful sheet may describe a failing design."""

from __future__ import annotations

from copy import deepcopy
from json import dumps
from operator import eq, le, ge

import sheets


def encode(x):
  return dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def interpret(book):
  table = book["figures"]
  sheets.check(table["columns"] == sheets.COLUMNS, "Column drift")
  indices = set()
  breaches = []
  for name, objects, left, rel, right, unit in table["rows"]:
    stamp = (name, tuple(objects))
    sheets.check(stamp not in indices and type(left) is int and type(right) is int and unit, "Unbound measurement")
    indices.add(stamp)
    if not {"=": eq, "<=": le, ">=": ge}[rel](left, right):
      breaches.append(name)
  sheets.check(indices, "Empty sheet")
  return breaches


def poison(book):
  yield "missing", None
  yield "syntax", b"{"
  yield "repeated_field", b'{"format":"texsys.calculation.sheet/1",' + encode(book)[1:]
  yield "status", encode(dict(book, passed=True))
  for col, method in enumerate(("id", "target", "measured", "inequality", "limit", "unit")):
    proposal = deepcopy(book)
    line = proposal["figures"]["rows"][0]
    line[col] = [line[0] + "_alt", line[1] + [0], line[2] + 1, "!=", line[4] + 1, line[5] + "^2"][col]
    yield method, encode(proposal)
  proposal = deepcopy(book)
  rows = proposal["figures"]["rows"]
  rows.pop()
  yield "truncated", encode(proposal)
  proposal = deepcopy(book)
  proposal["figures"]["rows"].reverse()
  yield "scrambled", encode(proposal)
  proposal = deepcopy(book)
  proposal["figures"]["resources"]["value"] -= 1
  yield "discount", encode(proposal)
  proposal = deepcopy(book)
  proposal["requirements"] = proposal["action"]
  yield "binding", encode(proposal)


def probe(item):
  recipe = item["profile"]["recipe"]
  source = item["pairs"]["reference"]
  records = {}
  for role, x in item["pairs"].items():
    plan = x["plan"]
    proof = x["result"]
    book = proof["sheet"]
    sheets.check(
      interpret(book) == proof["failures"] and (proof["state"] == "pass") == (not interpret(book)), "Lost finding"
    )
    sheets.check(book["action"] == proof["candidate"], "Action fingerprint mismatch")
    good = sheets.check_sheet(recipe, plan, encode(book))
    sheets.check(good == "pass", "Faithful reproduction rejected")
    records[role] = dict(faithful=good)
    if role == "reference":
      for key, raw in poison(book):
        status = sheets.check_sheet(recipe, plan, raw)
        expected = {"missing": "indeterminate", "syntax": "error", "repeated_field": "error"}.get(key, "fail")
        sheets.check(status == expected, "Report mutation not detected: " + key)
        records[role][key] = status
    else:
      for key, mix in [
        ("stale", source["result"]["sheet"]),
        ("swapped", dict(book, figures=source["result"]["sheet"]["figures"])),
      ]:
        sheets.check(encode(mix) != encode(book), "Equivalent figures")
        issue = sheets.check_sheet(recipe, plan, encode(mix))
        sheets.check(issue == "fail", "Replayed good sheet")
        records[role][key] = issue
  return records
