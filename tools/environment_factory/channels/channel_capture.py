"""Reconcile partial aggregate displays against simultaneous measured channels and the acquisition session."""

from __future__ import annotations

from collections import Counter
from hashlib import sha1
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "power_runs"))
import acquisition as previous  # noqa:E402
from acquisition import kernel, proof, solve, recipe, packet, judge, equivalence, prompt, observe, meters, project  # noqa:E402
from power_paths import grouped, source_batch, require, Outside, digest, fingerprint  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

__all__ = ["kernel", "proof", "solve", "recipe", "packet", "judge", "equivalence", "prompt", "observe"]
SCOPE = dict(previous.SCOPE, project="power-channels", version="22.0.0")
MARK = re.compile(previous.PREFIX + rb"Go with mark '([0-9_\-]+_testing)'")
START = re.compile(
  previous.PREFIX
  + rb"Response to client sent: Starting untimed measurement, maximum [1-9]\d* samples at 1000ms with 0 rampup samples"
)
STOP = re.compile(previous.PREFIX + rb"Response to client sent: Stopping untimed measurement")
END = re.compile(previous.PREFIX + rb"Completed test")
MISSING = ("Volts", "-1.000000", "Amps", "-1.000000", "PF", "-1.000000")


def file_join(value, stamp):
  if sha1(value).hexdigest() == stamp:
    return "bytes"
  # Compare only canonical *uniform* newline transformations. Preserve the original SHA-256 as the authority.
  plain = value.replace(b"\r\n", b"\n")
  require(b"\r" not in plain and value in (plain, plain.replace(b"\n", b"\r\n")), "mixed_line_endings")
  for name, candidate in (("lf", plain), ("crlf", plain.replace(b"\n", b"\r\n"))):
    if sha1(candidate).hexdigest() == stamp:
      return name
  raise Outside("acquisition_digest_mismatch")


def receipt(raw, logs, record):
  try:
    doc = loads(raw.decode("utf-8"))
  except (UnicodeError, ValueError, RecursionError) as err:
    raise Outside("invalid_capture_metadata") from err
  require(
    type(doc) is dict and type(doc.get("session_name")) is str and previous.LABEL.fullmatch(doc["session_name"]),
    "invalid_capture_marker",
  )
  marker = doc["session_name"] + "_testing"
  config = doc.get("ptd_config")
  require(type(config) is dict and type(config.get("channel")) is list, "missing_channel_registration")
  channels = config["channel"]
  require(
    len(channels) == 2 and all(type(i) is int for i in channels) and 1 == channels[0] < channels[1] <= 16,
    "ambiguous_channel_range",
  )
  calls = doc.get("ptd_messages")
  require(
    type(calls) is list and all(type(x) is dict and type(x.get("cmd")) is str for x in calls),
    "missing_acquisition_commands",
  )
  sessions = [x["cmd"] for x in calls if x["cmd"].startswith("Go,") and x["cmd"].endswith("_testing")]
  require(sessions == ["Go,1000,0," + marker], "changed_acquisition_session")
  files = doc.get("results")
  require(type(files) is dict, "missing_acquisition_receipt")
  links = {k: file_join(v, files.get(k)) for k, v in (("run_1/spl.txt", record), ("power/ptd_logs.txt", logs))}
  return marker, channels[1], links


def scope(logs, label):
  rows = logs.splitlines()
  require(len(rows) <= 500000, "acquisition_size")
  marks = [i for i, v in enumerate(rows) if MARK.fullmatch(v)]
  require(len(marks) == 1 and MARK.fullmatch(rows[marks[0]])[1] == label.encode("ascii"), "ambiguous_log_session")
  first = marks[0]
  segment = [r for r in rows[first:] if r]
  require(len(segment) >= 5 and START.fullmatch(segment[1]), "missing_acquisition_start")
  summaries = [i for i, s in enumerate(segment) if b"Avg watts" in s]
  require(len(summaries) == 1, "unbound_acquisition_total")
  last = summaries[0]
  match = previous.STATS.fullmatch(segment[last])
  require(match and int(match[4]) == int(match[5]), "invalid_acquisition_total")
  require(
    last >= 4 and STOP.fullmatch(segment[last - 2]) and END.fullmatch(segment[last - 1]), "acquisition_not_completed"
  )
  require(last == 4, "undecoded_measurement_event")
  require(not any(b"Go with mark " in v or START.fullmatch(v) for v in segment[last + 1 :]), "unexpected_session")
  lower, upper = [meters.elapsed(v[:23].decode("ascii")) for v in (segment[0], segment[last - 2])]
  avg, lo, hi = [meters.number(x.decode("ascii"), "W") for x in match.groups()[:3]]
  return lower, upper, int(match[4]), avg, lo, hi


def channels(row, count):
  require(
    row[0] == "Time" and tuple(row[2:3]) == ("Watts",) and tuple(row[4:10]) == MISSING and row[10] == "Mark",
    "partial_aggregate_fields",
  )
  total = meters.number(row[3], "Watts")
  n = (len(row) - 12) // 9
  require(2 <= count <= n <= 16 and len(row) == 12 + n * 9, "channel_count")
  values = []
  for slot in range(n):
    offset = 12 + slot * 9
    require(row[offset] == "Ch" + str(slot + 1), "channel_label")
    fields = row[offset + 1 : offset + 9]
    if slot < count:
      values.append(meters.reading(fields)[0])
    else:
      require(
        fields[::2] == ["Watts", "Volts", "Amps", "PF"]
        and all(meters.number(s, k) == 0 for k, s in zip(fields[::2], fields[1::2], strict=True)),
        "nonzero_padding_channel",
      )
  require(abs(sum(values) - total) <= count, "channel_sum_mismatch")
  return total, values


def verify_trace(header, logs, record):
  label, active, links = receipt(header, logs, record)
  start, end, n, avg, lo, hi = scope(logs, label)
  samples = record.splitlines()
  require(len(samples) == n and 61 <= n <= 100000, "session_sample_count")
  times = []
  power = []
  width = None
  partial = [0] * active
  for raw in samples:
    require(0 < len(raw) <= 4096 and raw.isascii(), "meter_row")
    row = raw.decode("ascii").split(",")
    if width is None:
      width = len(row)
    require(len(row) == width and width >= 30 and row[11] == label, "changed_acquisition_session")
    t = meters.elapsed(row[1])
    amount, values = channels(row, active)
    for i, v in enumerate(values):
      partial[i] += v
    times.append(t)
    power.append(amount)
  require(0 <= times[0] - start <= 3000 and 0 <= end - times[-1] <= 3000, "acquisition_time_boundary")
  require(min(power) == lo and max(power) == hi and abs(sum(power) - avg * n) <= n, "acquisition_statistics_conflict")
  return meters.complete(
    times,
    power,
    "sut",
    dict(
      method="ptd_channel_sum",
      marker=digest(label.encode()),
      active=active,
      columns=(width - 12) // 9,
      links=links,
      totals=dict(valid=n, avg_uw=avg, minimum_uw=lo, maximum_uw=hi, channel_sums_uw=partial),
    ),
  )


def collect(documents):
  info, runs = meters.index(documents)
  reports = {}
  waves = {}
  failures = Counter()
  relations = {}
  for key, items in sorted(runs.items()):
    issue = reports[key] = dict(members={k: dict(seal=v.seal) for k, v in items.items()}, issues=[], traces=[])
    try:
      require(items.keys() == previous.AUX | {"spl.txt"}, "partial_acquisition")
      primary = items["spl.txt"].read(meters.MAX_METER)
      header = items["server.json"].read(1 << 24)
      logs = items["ptd_logs.txt"].read(1 << 26)
      if b"Volts,-1.000000" in primary:
        sample = verify_trace(header, logs, primary)
      else:
        sample = previous.verify_trace(header, logs, primary)
      issue["members"]["spl.txt"].update(
        kind="sut", measurements=sample.stamp, trajectory=sample.shift, **sample.features
      )
      issue["traces"].append(sample.shift)
      waves.setdefault(sample.shift, sample)
      relations.setdefault(sample.shift, []).append(key)
    except Outside as exc:
      issue["issues"].append(str(exc))
      failures[str(exc)] += 1
  data = dict(
    system=info,
    runs=len(runs),
    roles=["sut"],
    ready=sum(not x["issues"] for x in reports.values()),
    blockers=dict(failures),
    series=len(waves),
    readings=sum(len(w.mw) for w in waves.values()),
    reports=reports,
    links=relations,
  )
  if failures:
    data["blocker"] = min(failures, key=lambda k: (-failures[k], k))
  return data, waves


def extract_set(documents):
  if not any(Path(d.key).name in previous.AUX for d in documents):
    return previous.extract_set(documents)
  data, waves = collect(documents)
  if data.get("blocker"):
    return data, []
  try:
    facts, coverage = project.session(waves)
  except Outside as exc:
    return dict(data, blocker=str(exc)), []
  data["reduction"] = coverage
  return data, [(coverage["keys"], dict(observed=facts, coverage=coverage, evidence=fingerprint(data)))]


def dependencies():
  return dict(base=source_batch.freeze(previous))


if __name__ == "__main__":
  raise SystemExit(grouped.cli(sys.modules[__name__]))
