"""Native local timestamps, uniform grids and contiguous windows. No interpolation or deduplication."""

from collections import Counter
from datetime import date, datetime, timedelta
from math import gcd
import re

from series_paths import require, Outside, fingerprint
from tabular import calendar

EPOCH = datetime(1970, 1, 1)
PATTERN = re.compile(r"(\d{1,4})([/.-])(\d{1,2})\2(\d{1,4})[ T](\d{1,2}):(\d\d)(?::(\d\d)(?:[.](\d{1,6}))?)?", re.ASCII)
HOURS = 6


def clocks(series):
  if all(type(t) in (datetime, date) for t in series):
    return [calendar(v) for v in series], "dates"
  require(all(type(t) is str for t in series), "mixed_clock_types")
  fields = []
  forms = set()
  for raw in series:
    m = PATTERN.fullmatch(raw.strip())
    require(m, "time_syntax")
    a, sep, b, c, h, minute, s, u = m.groups()
    year_first = len(a) == 4
    year = int(a if year_first else c)
    require(year_first or len(c) in (2, 4), "unknown_year")
    if not year_first and len(c) == 2:
      require(year <= 69, "short_year")
      year += 2000
    forms.add((year_first, sep))
    fields.append(
      (
        year,
        int(b if year_first else a),
        int(c if year_first else b),
        int(h),
        int(minute),
        int(s or 0),
        int((u or "").ljust(6, "0")),
      )
    )
  require(len(forms) == 1, "mixed_dates")
  candidates = []
  for order in ("ymd",) if forms.pop()[0] else ("mdy", "dmy"):
    try:
      dates = [datetime(y, b, a, *args) if order == "dmy" else datetime(y, a, b, *args) for y, a, b, *args in fields]
    except ValueError:
      continue
    candidates.append((dates, order))
  require(candidates and all(c[0] == candidates[0][0] for c in candidates), "ambiguous_or_invalid_date")
  return candidates[0]


def lattice(times):
  require(len(times) >= 24, "short_record")
  stamps, form = clocks(times)
  require(all(1990 <= x.year < 2100 and x.tzinfo is None for x in stamps), "unknown_epoch")
  ticks = []
  worst = 0
  for d in stamps:
    delta = d - EPOCH
    micros = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
    minutes = (micros + 30000000) // 60000000
    worst = max(worst, abs(micros - minutes * 60000000))
    ticks.append(minutes)
  require(worst <= 1000000, "off_grid")
  require(all(a <= b for a, b in zip(ticks, ticks[1:])), "time_reversal")
  step = gcd(60, *set(ticks))
  require(1 <= step <= 15 and any(b - a == step for a, b in zip(ticks, ticks[1:])), "unknown_cadence")
  slots = [n // step for n in ticks]
  count = Counter(slots)
  duplicate = {k for k, v in count.items() if v != 1}
  nominal = slots[-1] - slots[0] + 1
  require(nominal <= max(1440, 10 * len(slots)), "sparse_time_grid")
  gap = Counter(b - a for a, b in zip(slots, slots[1:]))
  one = 60 // step
  day = Counter(k // (24 * one) for k in count if k not in duplicate)
  stats = dict(
    dates=form,
    start=at(slots[0], one),
    end=at(slots[-1], one),
    native_step_s=60 * step,
    snap_error_us=worst,
    rows=len(times),
    expected=nominal,
    unique=len(count),
    duplicate_slots=len(duplicate),
    duplicate_rows=len(slots) - len(count),
    missing=nominal - len(count),
    longest_gap_slots=max(gap) - 1,
    known_days=len(day),
    full_clock_days=sum(v == 24 * one for v in day.values()),
    intervals=[[dt, n] for dt, n in sorted(gap.items())][:32],
    timeline=fingerprint(slots),
  )
  return slots, one, duplicate, stats


def at(n, one):
  return (EPOCH + timedelta(minutes=(n * 60) // one)).isoformat()


def windows(slots, one, duplicates, watts):
  """Highest observed peak. Break ties by highest total energy then earliest complete hour."""
  k = HOURS * one
  keep = {}
  repeated = {}
  conflicts = set()
  counts = Counter()
  for i, (t, x) in enumerate(zip(slots, watts, strict=True)):
    if x is None or x <= 0:
      counts["nonpositive" if x is not None else "missing"] += 1
    if t in duplicates:
      if repeated.setdefault(t, x) != x:
        conflicts.add(t)
    elif x is not None and x > 0:
      keep[t] = i
  candidates = []
  for start in keep:
    if start % one or start + k - 1 not in keep:
      continue
    if not all(start + j in keep for j in range(k)):
      continue
    values = [watts[keep[start + j]] for j in range(k)]
    candidates.append((max(values), sum(values), -start))
  days = Counter(t // (24 * one) for t in keep)
  info = dict(
    conflict_slots=len(conflicts),
    positive_unique=len(keep),
    missing_rows=counts["missing"],
    nonpositive_rows=counts["nonpositive"],
    complete_days=sum(v == 24 * one for v in days.values()),
    windows=len(candidates),
    profile=fingerprint(watts),
  )
  if not candidates:
    return None, info
  peak, total, neg = max(candidates)
  start = -neg
  ids = [keep[start + j] for j in range(k)]
  values = [watts[i] for i in ids]
  # Verify the reported sequence directly against the original local timestamps.
  if ids != list(range(ids[0], ids[0] + k)) or slots[ids[0] : ids[0] + k] != list(range(start, start + k)):
    raise Outside("window_discontinuity")
  info.update(
    start=at(start, one),
    end_exclusive=at(start + k, one),
    record_index=ids[0],
    peak_w=peak,
    integral_j=total * (3600 // one),
    window=fingerprint(values),
  )
  return values, info
