"""Compile heterogeneous engineering measurement collections through the existing periodic plant judge."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
from record_paths import periodic, local, require, check, fingerprint, Outside, source_batch  # noqa: E402
import cadence  # noqa: E402
import meters  # noqa: E402
import containers  # noqa: E402
from texsys.strict_json import loads  # noqa: E402

kernel = periodic.kernel
proof = periodic.proof
recipe = periodic.recipe
solve = periodic.solve
packet = periodic.packet
equivalence = periodic.equivalence
judge = periodic.judge
SCOPE = dict(
  project="recorded-power",
  version="13.0.1",
  title="Traceable equipment sizing from bounded meter collections",
  family="all_windows",
)


def dependencies():
  paths = [HOME / p for p in ("record_paths.py", "cadence.py", "meters.py", "containers.py")] + [
    Path(source_batch.__file__),
    HOME.parent / "delivery/partition.py",
  ]
  return dict(
    earlier=local.batches.freeze(periodic),
    modules={p.relative_to(local.ROOT).as_posix(): local.file_sha(p) for p in paths},
  )


def prompt(record):
  return (
    periodic.prompt(record)
    + "\nThese are recorded single-channel duty scenarios. The stated tick is the study step. Faster data use the maximum within each fully observed minute. Hourly records are represented as a constant hold over each nominal measurement interval. Only these modelled waveforms are in scope."
  )


def inherited(member):
  if member.size > containers.SHEET:
    return None
  if meters.groups_present(member.file, member.kind):
    return None
  try:
    facts, trace = periodic.observe(member.file.read_bytes())
  except Outside as e:
    if str(e) in {
      "unknown_power_unit",
      "meter_sum_mismatch",
      "missing_constituent",
      "contradictory_units",
      "duplicate_meter",
      "ambiguous_total",
      "incomplete_components",
      "tabular_reader_disagreement",
      "worksheet_reader_disagreement",
    }:
      raise
    return None
  return facts, dict(mode="prior", evidence=trace)


def project(member):
  if member.kind == "parquet":
    table = meters.schema(member.file)
    return dict(
      parquet=table, blocker="parquet_uninterpreted" if table["unit_labels"] else "no_explicit_parquet_units"
    ), []
  require(member.kind in ("text", "workbook"), "unhandled_medium")
  prior = inherited(member)
  if prior:
    facts, trace = prior
    return dict(schema="retained_prior", channels=1), [("prior", facts, trace)]
  if member.kind == "workbook":
    series, report = meters.workbook(member.file)
  else:
    series = meters.read_csv(member.file)
    report = {}
  require(len(series) <= 128, "channel_limit")
  rows = {}
  candidates = []
  for meter in series:
    label = "s" + str(meter.details.get("sheet", 0)) + "c" + str(meter.column)
    check(label not in rows, "Duplicated meter")
    point = rows[label] = dict(field=meter.name, kind=meter.kind, declared=meter.unit, count=len(meter.values))
    try:
      facts, trace = cadence.decide(meter)
      point.update(form=fingerprint(facts), rule=trace["series"]["rule"], windows=trace["series"]["windows"])
      candidates.append((label, facts, dict(mode="meter", evidence=trace)))
    except Outside as e:
      point["blocker"] = str(e)
  if not candidates:
    report["blocker"] = "no_eligible_channel" if not rows else "incomplete_measurements"
  return dict(report, channels=rows), candidates


def process(items):
  records = {}
  projections = []
  for member in sorted(items, key=lambda x: x.key):
    audit = dict(bytes=member.size, kind=member.kind, seal=member.seal)
    records[member.key] = audit
    try:
      info, probes = project(member)
      audit.update(detail=info, count=len(probes))
      if not probes:
        audit["blocker"] = info["blocker"]
      for label, facts, trace in probes:
        ref = fingerprint([member.key, member.seal, label])
        projections.append((ref, dict(path=member.key, item=member.seal, channel=label, observed=facts, trace=trace)))
    except Outside as exc:
      audit.update(blocker=str(exc), count=0)
  reasons = Counter(v["blocker"] for v in records.values() if "blocker" in v)
  result = dict(components=records, blockers=dict(reasons), objects=len(projections))
  if not projections:
    result["blocker"] = reasons.most_common(1)[0][0] if len(reasons) == 1 else "multiple_gaps"
  return result, projections


def extract(path, meta):
  require(not path.is_symlink() and local.file_sha(path) == meta["seal"], "raw_changed")
  return containers.visit(path, process)


def observe(raw):
  doc = loads(raw.decode("utf-8"))
  check(
    doc["format"] == source_batch.FORMAT and set(doc) == {"format", "source", "member", "engine", "dependency", "body"},
    "Invalid projection",
  )
  data = doc["body"]
  check(doc["member"] == fingerprint([data["path"], data["item"], data["channel"]]), "Member binding")
  facts = data["observed"]
  r = recipe(facts)
  kernel.validate(r)
  trace = data["trace"]
  check(trace["mode"] in ("prior", "meter"), "Unknown observation")
  evidence = trace["evidence"]
  masks = evidence["proof" if trace["mode"] == "prior" else "reduction"]["masks"]
  solution, _ = proof.solve(r)
  check(solution["masks"] == masks, "Lost counterexamples")
  return facts, dict(
    source=local.digest(raw),
    facts=fingerprint(facts),
    original=doc["source"],
    component=doc["member"],
    evidence=fingerprint(evidence),
    inventory=doc["dependency"],
    compiler=doc["engine"],
  )


if __name__ == "__main__":
  raise SystemExit(source_batch.cli(sys.modules[__name__]))
