"""Explicitly dimensioned, simultaneous meter series. A packet always refers to just one meter boundary."""

from __future__ import annotations
from decimal import Decimal, ROUND_CEILING, InvalidOperation
from collections import defaultdict
import re

from series_paths import require, digest, fingerprint, Outside
from tabular import table, timefields
from native_time import lattice, windows

WATTS = {"W": 1, "kW": 1000, "MW": 1000000}
POWER = re.compile(r"(?:\[\s*(W|kW|MW)\s*\]|\(\s*(W|kW|MW)\s*\))\s*$")
REAL = re.compile(r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][-+]?[0-9]{1,2})?")
MISSING = {"", "na", "n/a", "nan", "null", "-", "n.a."}


def clean(s):
  return " ".join(re.sub(r"[-_]+", " ", s.casefold()).split())


def classify(caption):
  """Name a meter family, without assuming that adjacent columns or meters are additive."""
  q = clean(caption)
  if re.fullmatch(r"q flow\s*,\s*in(?:\s*,\s*[\w .]+)?", q):
    return ("incident_heat", "incoming")
  if re.fullmatch(
    r"(?:(?:overall|total|[\w.]+)\s+)?(?:waste ?heat|heat (?:load|input|flow in)|cooling demand|thermal load)", q
  ):
    return ("incident_heat", "heat")
  if re.fullmatch(
    r"(?:overall |total )?(?:(?:electric(?:al)? |it |server )(?:load|power)|active power|power (?:demand|use|usage|consumption|input)|input power|load power)",
    q,
  ):
    return ("electrical_load", "power")
  return None


def columns(rows):
  clock = timefields(rows[0])[0]
  require(len(rows) > 2, "no_records")
  layered = type(rows[1][clock]) is str and clean(rows[1][clock]) in (
    "timestamp",
    "time stamp",
    "time",
    "date/time",
    "date time",
    "datetime",
    "utc",
  )
  units = rows[1] if layered else [None] * len(rows[0])
  channels = []
  labels = set()
  for index, raw in enumerate(rows[0]):
    if index == clock:
      continue
    m = POWER.search(raw)
    inline = next(x for x in m.groups() if x is not None) if m else None
    name = raw[: m.start()].strip() if m else raw.strip()
    separate = units[index]
    if type(separate) is str:
      separate = separate.strip()
      if (separate.startswith("(") and separate.endswith(")")) or (separate.startswith("[") and separate.endswith("]")):
        separate = separate[1:-1].strip()
    what = classify(name)
    if what is None:
      continue
    if inline and separate:
      require(inline == separate, "contradictory_units")
    unit = inline or separate
    require(unit in WATTS, "unknown_power_unit")
    label = clean(name)
    require(label not in labels, "duplicate_meter")
    labels.add(label)
    kind, group = what
    total = bool(re.search(r"\b(total|overall)\b", label)) and group != "incoming"
    channels.append(dict(kind=kind, group=group, column=index, name=name, unit=unit, total=total))
  require(0 < len(channels) <= 32, "explicit_power_meter")
  return clock, 2 if layered else 1, channels


def measurement(raw, unit):
  if raw is None:
    return None
  require(type(raw) in (int, float, str), "untyped_power")
  x = str(raw).strip()
  if x.casefold() in MISSING:
    return None
  require(len(x) <= 40 and REAL.fullmatch(x), "nonnumeric_power")
  try:
    y = Decimal(x) * WATTS[unit]
  except InvalidOperation as e:
    raise Outside("power_decimal") from e
  require(y.is_finite() and abs(y) <= 10**10, "meter_bounds")
  return y


def balances(channels, values):
  """For an explicit total accompanied by multiple named sibling meters, check every comparable row."""
  groups = defaultdict(list)
  for c in channels:
    groups[c["group"]].append(c)
  admitted = []
  receipts = []
  for group, items in groups.items():
    totals = [c for c in items if c["total"]]
    others = [c for c in items if not c["total"]]
    require(len(totals) <= 1, "ambiguous_total")
    if totals and others:
      require(len(others) >= 2, "incomplete_components")
      total = totals[0]["column"]
      parts = [k["column"] for k in others]
      residual = Decimal(0)
      matched = 0
      for row in zip(values[total], *(values[p] for p in parts), strict=True):
        if row[0] is None:
          continue
        require(None not in row, "missing_constituent")
        residual = max(residual, abs(row[0] - sum(row[1:])))
        matched += 1
      require(matched and residual <= Decimal("0.0001"), "meter_sum_mismatch")
      receipts.append(dict(boundary=group, total=total, parts=parts, compared=matched, maximum_abs_w=str(residual)))
    admitted.extend(totals or others)
  return admitted, receipts


def observe(raw):
  rows, reader = table(raw)
  clock, offset, channels = columns(rows)
  body = rows[offset:]
  slots, one, duplicates, stats = lattice([r[clock] for r in body])
  values = {c["column"]: [measurement(r[c["column"]], c["unit"]) for r in body] for c in channels}
  eligible, checked = balances(channels, values)
  choices = []
  metrics = []
  for c in eligible:
    watts = [int(x.to_integral_value(rounding=ROUND_CEILING)) if x is not None else None for x in values[c["column"]]]
    best, quality = windows(slots, one, duplicates, watts)
    metrics.append(dict(meter=c, quality=quality))
    if best:
      key = (c["kind"] != "incident_heat", not c["total"], -max(best), -sum(best), clean(c["name"]))
      choices.append((key, c, best, quality))
  require(choices, "no_complete_positive_window")
  _, chosen, duty, slice_info = min(choices, key=lambda row: row[0])
  observed = dict(kind=chosen["kind"], step_s=3600 // one, duty_w=duty)
  trace = dict(
    format="texsys.meter.window/1",
    source=digest(raw),
    facts=fingerprint(observed),
    reader=reader,
    header_rows=offset,
    clock_field=clock,
    clock=stats,
    channels=channels,
    balance=checked,
    eligible=metrics,
    chosen=chosen,
    window=slice_info,
    first_data_row=offset + slice_info["record_index"] + 1,
  )
  return observed, trace
