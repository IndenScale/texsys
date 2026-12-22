"""Counterfactual CSV re-exports of the retained real readings, with explicit mutations."""

from __future__ import annotations
from argparse import ArgumentParser
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ledger import release, local, check, load, seal, current, snapshot, version  # noqa: E402

ORIGIN = datetime(2020, 1, 1)


def render(wave, kind, step, variant):
  caption = "Heat load" if kind == "incident_heat" else "Active power"
  unit = {"same": "kW", "dimension": "kWh", "tiny": "mW", "none": ""}.get(variant, "W")
  shift = timedelta(hours=24 if variant == "shift" else 0)
  header = caption + " [" + unit + "]"
  rows = ["Time," + header]
  j = len(wave) // 2
  for i, demand in enumerate(wave):
    at = ORIGIN + shift + timedelta(seconds=i * step)
    reading = str(Decimal(demand) / 1000) if variant == "same" else str(demand)
    if i == j:
      if variant == "gap":
        continue
      if variant == "repeated":
        rows.append(f"{at},{demand}")
      if variant == "conflict":
        rows.append(f"{at},{demand + 2}")
      if variant == "reverse":
        at -= timedelta(seconds=3 * step)
      if variant == "jitter":
        at += timedelta(seconds=2)
      if variant == "missing":
        reading = ""
      if variant == "invalid":
        reading = "nan"
      if variant == "zero":
        reading = "0"
      if variant == "change":
        reading = str(demand + 1)
      if variant == "negative":
        reading = str(-demand)
    rows.append(f"{at},{reading}")
  if variant == "order":
    rows = [",".join(reversed(t.split(","))) for t in rows]
  return ("\n".join(rows) + "\n").encode()


def trial(recipe):
  f = recipe["observed"]
  wave = f["scenarios"][0]
  controls = {}
  original = None
  for item in (
    "plain",
    "same",
    "order",
    "shift",
    "change",
    "dimension",
    "none",
    "tiny",
    "gap",
    "repeated",
    "conflict",
    "reverse",
    "jitter",
    "missing",
    "invalid",
    "zero",
    "negative",
  ):
    raw = render(wave, f["kind"], f["step_s"], item)
    record = dict(input=local.digest(raw))
    try:
      facts, trace = current.observe(raw)
      status = "accepted"
      record.update(facts=version(facts), trace=version(trace))
      if item == "plain":
        check(facts == dict(f, scenarios=[wave]), "Re-export drift")
        original = facts
      if item in ("order", "shift", "same"):
        check(facts == original, "Physical profile changed")
      if item == "change":
        check(facts != original and sum(facts["scenarios"][0]) - sum(wave) == 1, "Missed change")
    except local.Outside as e:
      status = "indeterminate"
      record.update(issue=str(e))
    record.update(status=status)
    expected = "accepted" if item in {"plain", "same", "order", "shift", "change"} else "indeterminate"
    check(expected == status, "Missed source intervention " + item)
    controls[item] = record
  check(len({r["input"] for r in controls.values()}) == len(controls), "Insufficiently distinct probes")
  return controls


def precision():
  wave = [100] * 36
  raw = render(wave, "incident_heat", 600, "plain").replace(b",100\n", b",100.0000000000000000000000000001\n")
  records = {}
  proposal = dict(plan=[7, 0, 0, 0, 0, 0, 0, 0])
  for k, m in [("previous", current.envelope), ("corrected", current)]:
    facts, trace = m.observe(raw)
    r = m.recipe(facts)
    profile = local.qualified.bind(
      r,
      dict(
        origin="urn:" + local.digest(raw),
        seal=local.digest(raw),
        facts=version(facts),
        evidence=version(trace),
        extractor=version(local.batches.freeze(m)),
      ),
      m.kernel,
    )
    ticket = m.proof.solve(r)[0]
    hard, merit = m.judge(profile, local.qualified.certificate(profile, ticket, m.proof), proposal)
    records[k] = dict(facts=facts, decision=hard, quality=merit)
  check(
    records["previous"]["decision"]["status"] == "pass" and records["corrected"]["decision"]["status"] == "fail",
    "Boundary probe",
  )
  return dict(input=raw.decode(), proposal=proposal, outcomes=records)


def main(work, split, folder, pin, out):
  check(not out.exists(), "Preserve existing probes")
  snapshot(work, split)
  root = release(work, folder, split, pin)
  results = {}
  for key, v in load(root / "report.json")["tasks"].items():
    packet = load(root / "parts" / v["source"] / "packet.json")
    results[key] = dict(contract=v["contract"], probes=trial(packet["profile"]["recipe"]))
  release(work, folder, split, pin)
  local.write(
    out,
    dict(
      program=seal(Path(__file__)),
      release=seal(root.parent / "receipt.json"),
      format="texsys.meter.probes/1",
      split=split,
      cases=results,
      rounding=precision(),
    ),
  )
  print(len(results), seal(out))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("split")
  p.add_argument("folder")
  p.add_argument("--pin")
  a = p.parse_args()
  base = a.work.resolve()
  main(base, a.split, a.folder, a.pin, base / ("interventions-" + a.split + ".json"))
