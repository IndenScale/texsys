"""Exact displayed precision, redundant unit checks, and local dependency evidence for two heat sinks."""

from __future__ import annotations

from fractions import Fraction as F
from functools import lru_cache
from math import ceil, isclose
from pathlib import Path
import re
import sys

import pint

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cells import SIDES, NUM, RATIO, METRIC, SCOPE, require  # noqa:E402
from pdf_geometry import Incomplete  # noqa:E402

FACTORS = {"kw": 1000, "mw": 1000000}
UNITS = {
  "power": (rf"({NUM})(kw|mw)\(({NUM})(?:t|tons)\)", F("1055.05585262") * 12000 / 3600, 0),
  "flow": (rf"({NUM})(lpm)\(({NUM})gpm\)", 231 * F("0.0254") ** 3 * 1000, 0),
  "temperature": (rf"({NUM})(°c)\(({NUM})°f\)", F(5, 9), 32),
}


@lru_cache(maxsize=1)
def units():
  u = pint.UnitRegistry()
  for kind, val in (
    ("power", (12000 * u.Btu_it / u.hour).to("W").magnitude),
    ("flow", (u.gallon / u.minute * 1).to("L/min").magnitude),
    ("temperature", u.Quantity(33, "degF").to("degC").magnitude),
  ):
    require(isclose(float(UNITS[kind][1]), val, rel_tol=1.0e-10), "different_unit_definitions")
  return True


def displayed(text):
  require(re.fullmatch(NUM, text), "ambiguous_number")
  value = F(text.replace(",", ""))
  return value, F(1, 2 * 10 ** len(text.partition(".")[2]))


def rational(value):
  f = F(value)
  return [f.numerator, f.denominator]


def pair(kind, text):
  units()
  pattern, factor, zero = UNITS[kind]
  match = re.fullmatch(pattern, text)
  require(match is not None, "qualified_or_missing_unit")
  a, da = displayed(match[1])
  b, db = displayed(match[3])
  scale = FACTORS.get(match[2], 1)
  a *= scale
  da *= scale
  b = (b - zero) * factor
  db *= factor
  require(0 < a - da and a + da < 10**10 and 0 < b - db, "outside_quantity_range")
  low = max(a - da, b - db)
  high = min(a + da, b + db)
  return dict(
    unit={"power": "W", "flow": "L/min", "temperature": "degC"}[kind],
    si=match[1],
    secondary=match[3],
    primary=rational(a),
    radius=rational(da),
    converted=rational(b),
    converted_radius=rational(db),
    compatible=low <= high,
    overlap=[rational(low), rational(high)] if low <= high else None,
  )


def total(text):
  m = METRIC.fullmatch(text)
  require(m is not None, "expected_power")
  n, d = displayed(m[1])
  scale = FACTORS[m[2]]
  n *= scale
  d *= scale
  require(n > d and n + d < 10**10, "outside_power_range")
  ratio = None
  if m[3]:
    part, _ = displayed(m[3])
    ratio = n / (part * FACTORS[m[4] or m[2]]) if part > 0 else None
    require(ratio is not None and ratio.denominator == 1 and 1 <= ratio <= 1000, "pod_total_mismatch")
  return dict(
    unit="W", si=m[1], primary=rational(n), radius=rational(d), pod_count=int(ratio) if ratio else None, compatible=True
  )


def observe(name, text):
  group, field = name.split("/")
  if field in {"label", "unresolved"} or group == "column":
    return None
  if group == "fluid":
    require(text == "water", "qualified_or_unconfirmed_fluid")
    return dict(fluid="water", compatible=True)
  if group == "share":
    m = RATIO.fullmatch(text)
    require(m is not None and m[2] == field, "unknown_fraction")
    return dict(percentage=int(m[1]), compatible=True)
  if group == "it":
    return total(text)
  if group in {"supply", "return"}:
    return pair("temperature", text)
  if group in {"evaporator", "condenser"}:
    return pair("flow", text)
  if group in {"unit", "modular"} or group.startswith("block_"):
    return pair("power", text)
  raise Incomplete("unknown_scope")


def facts(values, visual):
  require(set(values) == set(visual), "incomplete_render")
  measured = {}
  issues = {}
  for key, cell in values.items():
    try:
      require(visual[key]["match"] is True, "visible_text_disagreement")
      require(not key.endswith("/unresolved"), "ambiguous_row_geometry")
      item = observe(key, cell.text)
      if item is not None:
        measured[key] = item
        require(item["compatible"], "paired_units_do_not_overlap")
    except Incomplete as exc:
      issues[key] = str(exc)
  return measured, issues


def dependencies(values):
  if "it/label" in values:
    yield "it", sorted(k for k in values if k.startswith(("it/", "share/")))
  for key in sorted(values):
    scope, field = key.split("/")
    if scope.startswith("block_") and field == "label":
      yield scope, sorted(k for k in values if k.startswith(("column/", scope + "/")))


def upper(record):
  return F(*record["primary"]) + F(*record["radius"])


def duty(scope, values, numbers):
  if scope == "it":
    ratio = [numbers["share/" + side]["percentage"] if "share/" + side in numbers else 0 for side in SIDES]
    require(sum(ratio) == 100, "inconsistent_shares")
    high = upper(numbers["it/total"])
    # One declared sink is a structural mode. For a declared split use both endpoints of the rounding interval.
    bands = [(p, p) if p in (0, 100) else (F(p) - F(1, 2), F(p) + F(1, 2)) for p in ratio]
    demand = [high * y / 100 for x, y in bands]
    provenance = dict(basis="it_as_heat", shares_pct=ratio, total_upper_w=rational(high), max_sum_w=rational(high))
  else:
    match = SCOPE.fullmatch(values[scope + "/label"].text)
    require(match is not None, "unrecognized_block")
    demand = [upper(numbers[scope + "/" + side]) for side in SIDES]
    provenance = dict(
      basis="block",
      halls=int(match[2]) if match[2] else None,
      core=bool(match[3]) if match[1] else None,
      max_sum_w=rational(sum(demand)),
    )
  require(all(0 <= a <= 500_000_000 for a in demand) and sum(demand) > 0, "unsupported_load")
  return dict(**provenance, branch_upper_w=list(map(rational, demand)), design_kw=[ceil(a / 1000) for a in demand])


def read_scopes(values, visual):
  numbers, issues = facts(values, visual)
  records = {}
  for scope, keys in dependencies(values):
    try:
      for k in keys:
        require(k not in issues, issues.get(k))
      item = duty(scope, values, numbers)
      r = dict(status="pass", values=item)
    except Incomplete as exc:
      r = dict(status="indeterminate", reason=str(exc))
    records[scope] = dict(r, requires=keys)
  require(records, "no_scoped_duties")
  return dict(quantities=numbers, blocked=issues, scopes=records)
