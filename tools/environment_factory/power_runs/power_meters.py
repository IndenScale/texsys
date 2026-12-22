"""Strict meter decoding. Use measured channel semantics only. No nominal power inferred from a system label."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime as Date
from decimal import Decimal
import json
from pathlib import PurePosixPath
import re
from power_paths import Outside, check, require, fingerprint, digest
from texsys.strict_json import loads

MS = 1000
MW = 1_000_000
MAX_METER = 32 * 1024**2
MAX_RECORDINGS = 2000
NUMBER = re.compile(r"([0-9]{1,8})(?:\.([0-9]{1,6}))?")
STAMP = re.compile(r"([0-9]{2})-([0-9]{2})-([0-9]{4}) ([0-9]{2}):([0-9]{2}):([0-9]{2})\.([0-9]{3})")
MARK = re.compile(r"[ -~]{1,256}")
NODE = re.compile(r"node_(0|[1-9][0-9]{0,4})\.txt")
LINK = re.compile(r"sw_([0-9]{1,4})\.txt")


def number(s, role):
  if type(s) is str and s.startswith("-"):
    raise Outside("negative_" + role)
  if type(s) is not str or not (m := NUMBER.fullmatch(s)):
    raise Outside("meter_" + role)
  return int(m[1]) * MW + int((m[2] or "").ljust(6, "0"))


def reading(tokens, aggregate=False):
  require(len(tokens) == 8 and tuple(tokens[::2]) == ("Watts", "Volts", "Amps", "PF"), "meter_tags")
  w, v, a, f = [number(tokens[i], tokens[i - 1]) for i in (1, 3, 5, 7)]
  require(0 < w <= 10**6 * MW and 0 < v <= 2000 * MW and 0 < a <= 20000 * MW and 0 < f <= MW, "meter_range")
  if not aggregate:
    # The active power must be compatible with the independently printed RMS readings.
    residual = abs(v * a * f - w * MW**2)
    require(residual <= max(MW**3 // 20, w * MW**2 // 100), "meter_factor_disagrees")
  return w, v, a, f


def elapsed(value):
  m = STAMP.fullmatch(value)
  require(m is not None, "meter_time")
  mo, d, y, h, mi, s, ms = map(int, m.groups())
  require(1990 <= y <= 2099, "meter_year")
  try:
    return (Date(y, mo, d, h, mi, s).toordinal() * 86400 + h * 3600 + mi * 60 + s) * MS + ms
  except ValueError as exc:
    raise Outside("meter_date") from exc


@dataclass(frozen=True)
class Trace:
  ticks: tuple[int, ...]
  mw: tuple[int, ...]
  clock: str
  stamp: str
  shift: str
  features: dict


def complete(times, powers, scope, features):
  require(61 <= len(times) == len(powers) <= 100000, "meter_count")
  # Each interval uses its right endpoint. There is no extrapolation at the ends.
  span = times[-1] - times[0]
  require(60000 <= span <= 28800000, "meter_span")
  intervals = tuple(b - a for a, b in zip(times, times[1:]))
  require(min(intervals) > 0, "meter_nonincreasing_time")
  require(max(intervals) <= 3000, "meter_interval_gap")
  require(0 < min(powers) <= max(powers) <= 10**6 * MW, "meter_power")
  rounded = tuple((p + 999) // 1000 for p in powers)
  raw = sum(p * t for p, t in zip(powers[1:], intervals, strict=True))
  value = sum(p * t for p, t in zip(rounded[1:], intervals, strict=True)) * 1000
  check(0 <= value - raw < 1000 * span, "Power quantization error")
  features.update(
    samples=len(times),
    minimum_ms=min(intervals),
    maximum_ms=max(intervals),
    first_ms=times[0],
    last_ms=times[-1],
    span_ms=span,
    peak_uw=max(powers),
    energy_nj=raw,
    upward_nj=value - raw,
  )
  measured = fingerprint([list(times), list(powers)])
  waveform = fingerprint([intervals, rounded])
  return Trace(intervals, rounded, scope, measured, waveform, features)


def spl(blob):
  try:
    lines = blob.decode("ascii").splitlines()
  except UnicodeError as exc:
    raise Outside("meter_encoding") from exc
  require(lines and len(lines) <= 100002 and len(lines[-1]) <= 4096, "meter_size")
  if not lines[-1]:
    lines.pop()
  times = []
  powers = []
  marker = None
  count = None
  for value in lines:
    require(0 < len(value) <= 4096 and all(32 <= ord(c) < 127 for c in value), "meter_row")
    t = value.split(",")
    require(
      12 <= len(t) <= 156
      and (len(t) - 12) % 9 == 0
      and t[0] == "Time"
      and t[10] == "Mark"
      and MARK.fullmatch(t[11]) is not None,
      "meter_format",
    )
    size = (len(t) - 12) // 9
    if marker is None:
      marker = t[11]
      count = size
    require(t[11] == marker and size == count, "meter_segment_changed")
    times.append(elapsed(t[1]))
    w, v, a, _ = reading(t[2:10], bool(size))
    if size:
      channels = []
      for i in range(size):
        pos = 12 + 9 * i
        require(t[pos] == "Ch" + str(i + 1), "meter_channel")
        channels.append(reading(t[pos + 1 : pos + 9]))
      require(abs(sum(x[0] for x in channels) - w) <= size, "meter_sum_disagrees")
      require(
        abs(sum(x[1] for x in channels) - v * size) <= size and abs(sum(x[2] for x in channels) - a * size) <= size,
        "meter_mean_disagrees",
      )
    powers.append(w)
  return complete(times, powers, "sut", dict(channels=count, marker=digest(marker.encode())))


def unique(items):
  result = {}
  for k, v in items:
    require(k not in result, "duplicate_event_field")
    result[k] = v
  return result


def invalid(_):
  raise Outside("invalid_event_number")


def parse_number(value):
  require(len(value) <= 24 and re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,9})?", value), "event_number")
  return Decimal(value)


def events(blob):
  try:
    lines = blob.decode("utf8").splitlines()
    require(1 <= len(lines) <= 100005, "event_budget")
    for line in lines:
      require(line.startswith(":::MLLOG ") and len(line) <= 4096, "event_line")
      event = json.loads(line[9:], object_pairs_hook=unique, parse_constant=invalid, parse_float=parse_number)
      require(
        type(event) is dict
        and event.keys() == {"namespace", "key", "time_ms", "value", "event_type", "metadata"}
        and event["namespace"] == ""
        and type(event["key"]) is str
        and type(event["event_type"]) is str
        and type(event["time_ms"]) is int
        and 631152000000 <= event["time_ms"] < 4102444800000,
        "event_format",
      )
      meta = event["metadata"]
      require(
        meta == ""
        or type(meta) is dict
        and meta.keys() <= {"file", "lineno", "node_id", "switch_id", "measurement_type", "host"},
        "event_annotation",
      )
      if meta:
        for it, obj in meta.items():
          require(
            type(obj) in (int, str) and len(str(obj)) <= 1000 and (it != "measurement_type" or obj in ("AC", "DC")),
            "event_annotation",
          )
      yield event
  except Outside:
    raise
  except (ValueError, UnicodeError, RecursionError, OverflowError) as exc:
    raise Outside("invalid_event_json") from exc


def mllog(blob, channel="node"):
  frames = list(events(blob))
  if channel == "switch" and len(frames) == 1:
    row = frames[0]
    require(
      row["event_type"] == "POINT_IN_TIME"
      and row["key"] == "interconnect_power_est"
      and "switch_id" in row["metadata"]
      and "node_id" not in row["metadata"]
      and type(row["value"]) in (int, Decimal)
      and 0 <= row["value"] <= 10**6,
      "unsupported_interconnect",
    )
    return None
  require(
    len(frames) >= 3
    and frames[0]["key"] == "power_measurement_start"
    and frames[-1]["key"] == "power_measurement_stop"
    and frames[0]["event_type"] == "INTERVAL_START"
    and frames[-1]["event_type"] == "INTERVAL_END"
    and all(x["value"] in (None, "null") for x in [frames[0], frames[-1]]),
    "event_extent",
  )
  a, b = frames[0]["time_ms"], frames[-1]["time_ms"]
  require(a < b, "reversed_extent")
  meta = [f["metadata"] for f in frames if f["metadata"]]
  require(not any(("switch_id" if channel == "node" else "node_id") in m for m in meta), "ambiguous_meter_boundary")
  require(
    all(len({m[q] for m in meta if q in m}) <= 1 for q in ("host", "measurement_type", "node_id", "switch_id")),
    "event_boundary_changed",
  )
  if channel == "switch":
    require(any("switch_id" in m for m in meta), "ambiguous_link")
  conversion = None
  times = []
  powers = []
  for event in frames[1:-1]:
    at = event["time_ms"]
    require(event["event_type"] == "POINT_IN_TIME" and a <= at <= b, "outside_event_extent")
    val = event["value"]
    require(type(val) in (int, Decimal), "event_value")
    if event["key"] == "conversion_eff":
      require(conversion is None and not times and 0 < val <= 1, "invalid_efficiency")
      conversion = str(val)
      continue
    require(event["key"] == "power_reading" and 0 < val <= 10**6 and val * MW == int(val * MW), "event_power")
    times.append(at)
    powers.append(int(val * MW))
  require(times and times[0] - a <= 3000 and b - times[-1] <= 3000, "unmeasured_extremes")
  return complete(times, powers, channel, dict(conversion_unapplied=conversion, start=a, stop=b))


def system(raw):
  try:
    obj = loads(raw.decode("utf-8"))
  except (ValueError, UnicodeError, RecursionError) as exc:
    raise Outside("invalid_system") from exc
  require(
    type(obj) is dict and type(obj.get("system_name")) is str and 1 <= len(obj["system_name"].strip()) <= 350,
    "missing_system",
  )
  units = obj.get("number_of_nodes")
  require(
    type(units) in (int, str) and re.fullmatch(r"[1-9][0-9]{0,3}", str(units)) and int(units) <= 512,
    "unknown_meter_count",
  )
  role = obj.get("system_type")
  require(role is None or type(role) is str, "ambiguous_profile")
  return dict(
    nodes=int(units),
    scope=(role or "").strip().casefold() if role else "unspecified",
    identity=fingerprint(obj["system_name"].strip()),
    declaration=digest(raw),
  )


def index(documents):
  require(len(documents) <= 4096 and sum(d.size for d in documents) <= 1024**3, "duty_set_budget")
  groups = defaultdict(dict)
  profile = None
  for d in sorted(documents, key=lambda d: d.key):
    rel = PurePosixPath(d.key)
    if d.key == "system.json":
      require(profile is None, "duplicate_system")
      profile = system(d.read(1 << 22))
      continue
    require(
      len(rel.parts) == 2
      and rel.as_posix() == d.key
      and ".." not in rel.parts
      and rel.name not in groups[rel.parent.name],
      "missing_run_identity",
    )
    groups[rel.parent.name][rel.name] = d
  require(profile is not None and 1 <= len(groups) <= MAX_RECORDINGS, "missing_system_or_run")
  return profile, groups


def collect(documents):
  system_info, groups = index(documents)
  issues = Counter()
  inputs = {}
  waves = {}
  evidence = {}
  bad = []
  roles = set()
  for key, files in sorted(groups.items()):
    row = inputs[key] = dict(issues=[], members={}, traces=[])

    def missing(reason, row=row):
      issues[reason] += 1
      if reason not in row["issues"]:
        row["issues"].append(reason)

    nodes = set()
    local = {}
    for name, doc in sorted(files.items()):
      item = row["members"][name] = dict(seal=doc.seal)
      try:
        blob = doc.read(MAX_METER)
        if name == "spl.txt":
          roles.add("sut")
          trace = spl(blob)
        elif m := NODE.fullmatch(name):
          roles.add("node")
          nodes.add(int(m[1]))
          trace = mllog(blob)
        elif LINK.fullmatch(name) or name == "total_power.txt":
          # Ancillary switch and cumulative energy data have a different measurement boundary.
          # They are accounted for but never added to node-level samples.
          if name == "total_power.txt":
            require(re.fullmatch(rb"Total Power Usage: [0-9]+(?:\.[0-9]+)? kWh\s*", blob), "ambiguous_summary")
            item["excluded"] = "reported_total_energy"
          else:
            ancillary = mllog(blob, "switch")
            item["excluded"] = "separate_interconnect" if ancillary else "interconnect_estimate"
          continue
        else:
          raise Outside("unknown_meter_role")
        item.update(kind=trace.clock, measurements=trace.stamp, trajectory=trace.shift, **trace.features)
        local.setdefault(trace.shift, trace)
        row["traces"].append(trace.shift)
      except Outside as exc:
        item.update(blocker=str(exc))
        missing(str(exc))
    if nodes and len(set(row["traces"])) != len(row["traces"]):
      missing("duplicate_primary_trace")
    if "spl.txt" in files:
      if len(files) != 1:
        missing("mixed_meter_boundary")
    else:
      n = system_info["nodes"]
      if nodes not in (set(range(n)), set(range(1, n + 1))):
        missing("incomplete_node_population")
    if not local and not row["issues"]:
      missing("no_primary_trace")
    if row["issues"]:
      bad.append(key)
    else:
      for key_id, trace in sorted(local.items()):
        waves.setdefault(key_id, trace)
        evidence.setdefault(key_id, []).append(key)
  if len(roles) > 1:
    issues["mixed_meter_boundary"] += 1
  if not waves and not issues:
    issues["no_qualified_series"] += 1
  summary = dict(
    system=system_info,
    roles=sorted(roles),
    runs=len(groups),
    ready=len(groups) - len(bad),
    blockers=dict(issues),
    series=len(waves),
    readings=sum(len(v.mw) for v in waves.values()),
    reports=inputs,
    links=evidence,
  )
  if issues:
    summary["blocker"] = next(iter(sorted(issues, key=lambda s: (-issues[s], s))))
  return summary, waves
