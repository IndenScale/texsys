"""Resolve an aggregate active power measurement against its PTD acquisition and group receipt."""

from __future__ import annotations
from collections import Counter
from hashlib import sha1
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import electric as previous  # noqa:E402
from electric import kernel, proof, solve, recipe, packet, judge, equivalence, prompt, observe, meters, project  # noqa:E402
from power_paths import grouped, source_batch, require, Outside, digest, fingerprint  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

__all__ = ["kernel", "proof", "recipe", "solve", "packet", "judge", "equivalence", "prompt", "observe"]
SCOPE = dict(previous.SCOPE, project="recorded-supply", version="20.1.0")
AUX = {"server.json", "ptd_logs.txt"}
PREFIX = rb"[0-9]{2}-[0-9]{2}-[0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}: "
EXCHANGE = re.compile(PREFIX + rb"Response to client sent: ")
HEADER = re.compile(PREFIX + rb"Response to client sent: Last ([0-9]{1,6}) samples from sum channel")
STATS = re.compile(
  PREFIX
  + rb"Avg watts ([.0-9]{1,16}), min watts ([.0-9]{1,16}), max watts ([.0-9]{1,16}), samples ([0-9]{1,6}), errors 0, valid ([0-9]{1,6})"
)
LABEL = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}")


def identity(meta, primary, history):
  try:
    record = loads(meta.decode("utf8"))
  except (ValueError, RecursionError, UnicodeError) as e:
    raise Outside("invalid_capture_metadata") from e
  require(
    type(record) is dict and type(record.get("session_name")) is str and LABEL.fullmatch(record["session_name"]),
    "invalid_capture_marker",
  )
  ptd = record.get("ptd_config")
  require(type(ptd) is dict and type(ptd.get("channel")) is list, "absent_channel_range")
  channels = ptd["channel"]
  require(
    len(channels) == 2 and all(type(n) is int for n in channels) and 1 <= channels[0] < channels[1] <= 16,
    "ambiguous_channel_range",
  )
  members = record.get("results")
  require(
    type(members) is dict
    and all(
      members.get(k) == sha1(v).hexdigest() for k, v in (("run_1/spl.txt", primary), ("power/ptd_logs.txt", history))
    ),
    "inconsistent_acquisition_receipt",
  )
  return (record["session_name"] + "_testing").encode("ascii"), channels


def verify_trace(header, logs, primary):
  # PTD's result hashes provide a join only. Membership in a particular source tree is checked using SHA-256.
  marker, channels = identity(header, primary, logs)
  samples = primary.splitlines()
  require(61 <= len(samples) <= 100000 and all(0 < len(s) <= 4096 for s in samples), "aggregate_sample_count")
  messages = logs.splitlines()
  require(len(messages) <= 500000, "acquisition_size")
  offsets = [(i, int(match[1])) for i, line in enumerate(messages) if (match := HEADER.fullmatch(line))]
  require(offsets, "missing_explicit_sum")
  start, n = offsets[-1]
  require(start > 0 and n == len(samples) and start + n < len(messages), "aggregate_length")
  stats = STATS.fullmatch(messages[start - 1])
  require(stats and int(stats[4]) == int(stats[5]) == n, "incomplete_sum")
  avg, low, high = (meters.number(x.decode("ascii"), "W") for x in stats.groups()[:3])
  times = []
  powers = []
  for i, entry in enumerate(samples, 1):
    raw, sep, token = entry.rpartition(b",Mark,")
    require(sep and token == marker and raw.isascii(), "capture_marker_mismatch")
    reference = (
      EXCHANGE.sub(b"", messages[start + i], count=1) if EXCHANGE.match(messages[start + i]) else messages[start + i]
    )
    require(reference == raw, "different_capture")
    values = raw.decode("ascii").split(",")
    require(len(values) == 10 and values[0] == "Time", "unsupported_sum_channel_fields")
    times.append(meters.elapsed(values[1]))
    watts, _, _, _ = meters.reading(values[2:], aggregate=True)
    powers.append(watts)
  if start + n + 1 < len(messages):
    require(not EXCHANGE.sub(b"", messages[start + n + 1], count=1).startswith(b"Time,"), "extra_measurement")
  require(
    low == min(powers) and high == max(powers) and abs(n * avg - sum(powers)) <= n, "aggregate_statistics_conflict"
  )
  return meters.complete(
    times,
    powers,
    "sut",
    dict(
      marker=digest(marker),
      method="ptd_sum",
      channel_field=channels,
      summary=dict(mean_uw=avg, minimum_uw=low, maximum_uw=high, valid=n),
      lines=[start + 2, start + n + 1],
    ),
  )


def collect(documents):
  info, runs = meters.index(documents)
  reports = {}
  waves = {}
  links = {}
  reasons = Counter()
  ready = 0
  for key, parts in sorted(runs.items()):
    detail = reports[key] = dict(issues=[], members={k: dict(seal=v.seal) for k, v in parts.items()}, traces=[])
    try:
      require(parts.keys() == AUX | {"spl.txt"}, "partial_acquisition")
      trace = verify_trace(
        parts["server.json"].read(1 << 24), parts["ptd_logs.txt"].read(1 << 26), parts["spl.txt"].read(meters.MAX_METER)
      )
      primary = detail["members"]["spl.txt"]
      primary.update(kind="sut", measurements=trace.stamp, trajectory=trace.shift, **trace.features)
      waves.setdefault(trace.shift, trace)
      links.setdefault(trace.shift, []).append(key)
      detail["traces"].append(trace.shift)
      ready += 1
    except Outside as e:
      detail["issues"].append(str(e))
      reasons[str(e)] += 1
  record = dict(
    system=info,
    runs=len(runs),
    roles=["sut"],
    ready=ready,
    blockers=dict(reasons),
    series=len(waves),
    readings=sum(len(w.mw) for w in waves.values()),
    reports=reports,
    links=links,
  )
  if reasons:
    record["blocker"] = min(reasons, key=lambda k: (-reasons[k], k))
  return record, waves


def extract_set(documents):
  if not any(Path(d.key).name in AUX for d in documents):
    return previous.extract_set(documents)
  details, waves = collect(documents)
  if details.get("blocker"):
    return details, []
  try:
    facts, cover = project.session(waves)
  except Outside as e:
    return dict(details, blocker=str(e)), []
  details["reduction"] = cover
  return details, [(cover["keys"], dict(observed=facts, coverage=cover, evidence=fingerprint(details)))]


def dependencies():
  return dict(base=source_batch.freeze(previous))


if __name__ == "__main__":
  raise SystemExit(grouped.cli(sys.modules[__name__]))
