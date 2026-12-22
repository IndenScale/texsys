"""Construct the exact native windows or explicitly conservative, whole-minute peak envelopes."""

from __future__ import annotations

from datetime import timedelta
from math import gcd
import numpy as np

from record_paths import check, require, fingerprint, periodic, local
from meters import EPOCH
import separation


def clock(t):
  return (EPOCH + timedelta(seconds=int(t))).isoformat()


def raster(meter):
  ticks = meter.seconds
  flags = meter.groups
  duty = meter.values
  n = len(ticks)
  require(n >= 6, "too_few_samples")
  change = np.diff(ticks)
  same_group = flags[1:] == flags[:-1]
  require(np.all(change[same_group] >= 0), "time_reversal")
  jumps = change[same_group & (change > 0)]
  require(len(jumps), "unknown_clock_step")
  duration = int(np.gcd.reduce(jumps))
  require(
    duration > 0
    and duration <= 3600
    and 3600 % duration == 0
    and np.sum(jumps == duration) >= 0.5 * len(jumps)
    and np.all(ticks % duration == 0),
    "nonuniform_clock",
  )
  require(duration >= 60 or 60 % duration == 0, "nonintegral_peak_bin")
  require(duration < 60 or duration % 60 == 0, "partial_minutes")
  # A label returning at a later row is never grounds for silently sorting separate experiments.
  bounds = np.r_[0, np.flatnonzero(~same_group) + 1, n]
  observed_groups = [int(flags[i]) for i, j in zip(bounds[:-1], bounds[1:], strict=True) if (duty[i:j] > 0).any()]
  require(len(set(observed_groups)) == len(observed_groups), "interleaved_identifiers")
  repeated = (change == 0) & same_group
  blocked = np.r_[False, repeated] | np.r_[repeated, False]
  valid = (duty > 0) & ~blocked
  contiguous = (change == duration) & same_group
  breaks = (~valid[1:]) | (~valid[:-1]) | (~contiguous)
  edges = np.r_[0, np.flatnonzero(breaks) + 1, n]
  starts = edges[:-1]
  lengths = edges[1:] - edges[:-1]
  needed = 21600 // duration
  candidates = []
  for i in np.flatnonzero(lengths >= needed):
    first = int(starts[i])
    base = int(ticks[first])
    align = (-base % 3600) // duration
    last = first + int(lengths[i]) - needed
    candidates.extend(range(first + align, last + 1, 3600 // duration))
  require(candidates, "no_complete_six_hour_segment")
  dt = 60 if duration < 60 else gcd(duration, 900) if duration > 900 else duration
  require(
    dt % 60 == 0 and 3600 % dt == 0 and 0 < len(candidates) <= 20000 and len(candidates) * (21600 // dt) <= 4000000,
    "waveform_size_limit",
  )
  rows = []
  increase = 0
  energy = 0
  for start in candidates:
    wave = duty[start : start + needed]
    check(
      ticks[start + needed - 1] - ticks[start] == 21600 - duration
      and int(ticks[start]) % 3600 == 0
      and flags[start + needed - 1] == flags[start],
      "Segment drift",
    )
    if dt == duration:
      projected = wave
    elif dt > duration:
      projected = wave.reshape(-1, dt // duration).max(axis=1)
    else:
      projected = np.repeat(wave, duration // dt)
    joules = int(wave.sum()) * duration
    delta = int(projected.sum()) * dt - joules
    check(
      len(projected) * dt == 21600 and delta >= 0 and (dt > duration or not delta) and wave.max() == projected.max(),
      "Projection error",
    )
    energy += joules
    increase += delta
    rows.append(projected)
  data = np.stack(rows)
  meta = dict(
    clock_column=meter.time_column,
    segment_columns=meter.tag_columns,
    name=meter.name,
    column=meter.column,
    source_units=meter.unit,
    kind=meter.kind,
    readers=meter.details,
    rows=n,
    first=clock(ticks[0]),
    last=clock(ticks[-1]),
    clock_s=duration,
    model_step_s=dt,
    rule="native" if dt == duration else "minute_maximum" if dt > duration else "constant_hold",
    duplicate_pairs=int(repeated.sum()),
    ignored_duplicate_rows=int(blocked.sum()),
    valid_rows=int(valid.sum()),
    gap_count=int(np.sum((change > duration) & same_group)),
    restarts=int(np.sum(~same_group)),
    longest_run_s=int(lengths.max()) * duration,
    moments=local.digest(ticks.astype("<i8").tobytes()),
    profile=local.digest(duty.astype("<i8").tobytes()),
    segments=local.digest(flags.astype("<i4").tobytes()),
    windows=len(candidates),
    starts=fingerprint(candidates),
    all_overlapping_j=energy,
    added_j=increase,
    peak_w=int(data.max()),
  )
  return data, candidates, meta


def decide(meter):
  waves, lines, info = raster(meter)
  dt = info["model_step_s"]
  peak = info["peak_w"]
  require(peak > 10, "insufficient_measurement_scale")
  p = periodic.kernel.study(peak)["rating_w"]
  high = waves.max(axis=1)
  total = waves.sum(axis=1)
  top = min(range(len(lines)), key=lambda i: (-int(high[i]), -int(total[i]), lines[i]))
  reduction = separation.reduce(waves, dt, p, top)
  indices = reduction["cases"]
  facts = dict(kind=meter.kind, step_s=dt, scenarios=waves[indices].tolist())
  ticket, design = periodic.proof.solve(periodic.recipe(facts))
  check(reduction["masks"] == ticket["masks"], "Mismatch on complete envelope")
  check(not separation.simulate(waves, dt, p, design["plan"]).any(), "Nominal replay failure")
  anchors = [
    dict(start=clock(meter.seconds[lines[i]]), group=int(meter.groups[lines[i]]), input_record=lines[i], frame=i)
    for i in indices
  ]
  return facts, dict(series=info, anchors=anchors, reduction=reduction)
