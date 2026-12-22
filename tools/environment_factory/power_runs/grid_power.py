"""Recompile all admitted meter collections at the original sample interval, retaining the old admission history."""

from __future__ import annotations
from pathlib import Path
import sys
from collections import defaultdict

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "recordings")]
import electric as dispatch  # noqa:E402
import bank  # noqa:E402
import separation  # noqa:E402
from electric import kernel, proof, recipe, solve, packet, equivalence, judge, project  # noqa:E402
from power_paths import Outside, require, check, source_batch, file_sha, fingerprint, digest  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

__all__ = ["kernel", "proof", "recipe", "solve", "packet", "equivalence", "judge"]
SCOPE = dict(dispatch.SCOPE, project="native-grid-power", title="Metered duty across every intact six-hour window")


def dependencies():
  return dict(samples=source_batch.freeze(bank), cycle=source_batch.freeze(dispatch))


def prompt(record):
  return (
    dispatch.prompt(record)
    + """

For these complete six-hour windows each phase is one hour. For electrical
demand the plant supplies power and a store discharges to meet deficits.
For incident heat the plant rejects heat and the register tracks excess heat
held by the buffer. Each reading is a constant load over the source time step.
Bounds apply independently over every recorded window and nominal time step."""
  )


def histories(member, pending):
  if pending[0][1]["trace"]["mode"] == "prior":
    check(len(pending) == 1, "Ambiguous legacy meter")
    body = pending[0][1]
    f = body["observed"]
    evidence = body["trace"]["evidence"]["prior"]
    first = dict(kind=f["kind"], step_s=f["step_s"], duty_w=f["scenarios"][0])
    _, labels, rows = separation.streams(member.file.read_bytes(), first, evidence)
    yield body["channel"], rows.reshape(-1), list(range(0, rows.size, rows.shape[1])), first["step_s"], labels
    return
  meters = bank.meters
  columns = meters.workbook(member.file)[0] if member.kind == "workbook" else meters.read_csv(member.file)
  for meter in columns:
    label = "s" + str(meter.details.get("sheet", 0)) + "c" + str(meter.column)
    if not any(v["channel"] == label for _, v in pending):
      continue
    _, starts, meta = bank.cadence.raster(meter)
    check(
      any(v["trace"]["evidence"]["series"] == meta and v["channel"] == label for _, v in pending),
      "Recorded clock changed",
    )
    yield label, meter.values, starts, meta["clock_s"], starts


def detailed(body, values, starts, step, labels):
  facts = body["observed"]
  peak = max(map(max, facts["scenarios"]))
  require(peak > 10, "insufficient_measurement_scale")
  settings = kernel.parameters(peak * 1000, "six_hours")
  tables, peaks, indices, scales = project.grid(values, starts, step, settings)
  check(int(peaks.max()) == peak * 1000, "Sampled peak changed")
  result, reduction = project.reduce_set(
    tables, peaks, indices, scales, settings, labels, [21600000] * len(labels), "six_hours", facts["kind"]
  )
  earlier = bank.proof.solve(bank.recipe(facts))[0]
  a, b = [tuple(int(x, 16) for x in f["masks"]) for f in (earlier, reduction)]
  admitted = sum((x & ~y).bit_count() for x, y in zip(a, b, strict=True))
  excluded = sum((y & ~x).bit_count() for x, y in zip(a, b, strict=True))
  check(not admitted and (step < 60 or not excluded), "Changed reference domain")
  return dict(
    body,
    observed=result,
    previous=fingerprint(facts),
    coverage=reduction,
    comparison=dict(old=earlier["feasible"], restored=excluded, admitted=admitted, step_s=step),
  )


def process(items):
  audit, earlier = bank.process(items)
  pending = defaultdict(list)
  result = []
  for ref, body in earlier:
    pending[(body["path"], body["item"])].append((ref, body))
  ledger = audit["native"] = {}
  for member in sorted(items, key=lambda m: m.key):
    key = (member.key, member.seal)
    if key not in pending:
      continue
    entries = pending.pop(key)
    index = {b["channel"]: (k, b) for k, b in entries}
    check(len(index) == len(entries), "Conflicting inherited channel")
    for name, *inputs in histories(member, entries):
      ref, body = index.pop(name)
      try:
        detail = detailed(body, *inputs)
        ledger[ref] = dict(details=detail["comparison"], coverage=fingerprint(detail["coverage"]))
        result.append((ref, detail))
      except Outside as e:
        ledger[ref] = dict(blocker=str(e))
    check(not index, "Recorded channel unavailable")
  check(not pending and len(earlier) == len(ledger), "Missing component")
  if earlier and not result:
    audit["blocker"] = "unsupported_native_rate"
  return audit, result


def extract(path, meta):
  require(not path.is_symlink() and file_sha(path) == meta["seal"], "raw_changed")
  return bank.containers.visit(path, process)


def observe(raw):
  item = loads(raw.decode())
  body = item["body"]
  facts = body["observed"]
  ref = fingerprint([body["path"], body["item"], body["channel"]])
  check(
    item["format"] == source_batch.FORMAT
    and ref == item["member"]
    and body["coverage"]["supports"] == fingerprint(facts),
    "Meter binding lost",
  )
  r = recipe(facts)
  kernel.validate(r)
  check(proof.solve(r)[0]["masks"] == body["coverage"]["masks"], "Full window disagreement")
  return facts, dict(
    source=digest(raw),
    facts=fingerprint(facts),
    original=item["source"],
    component=ref,
    inventory=item["dependency"],
    history=fingerprint(body["trace"]),
    reduction=fingerprint(body["coverage"]),
    compiler=item["engine"],
  )


if __name__ == "__main__":
  raise SystemExit(source_batch.cli(sys.modules[__name__]))
