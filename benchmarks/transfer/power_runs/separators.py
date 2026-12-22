"""Record every single input insertion and replay a raw timestamp sweep independent of the phase compressor."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
from statistics import median
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from measurements import driver, grouped, check, save, read, seal, fingerprint, RATING  # noqa:E402


def original(file):
  lines = file.read_text(encoding="utf-8").splitlines()
  if file.name == "spl.txt":
    data = [s.split(",") for s in lines if s]
    dates = [datetime.strptime(x[1], "%m-%d-%Y %H:%M:%S.%f") for x in data]
    times = [(dt - dates[0]) // timedelta(milliseconds=1) for dt in dates]
    values = [int(Decimal(x[3]) * 10**6) for x in data]
  else:
    records = [json.loads(line.partition(" ")[2], parse_float=Decimal) for line in lines]
    items = [r for r in records if r["key"] == "power_reading"]
    times = [r["time_ms"] - items[0]["time_ms"] for r in items]
    values = [int(r["value"] * 10**6) for r in items]
  return times, values


def scan(t, w, rate, plan, prefix):
  # In microW, 1/6 ms and one tenth of energy register units, with unlimited integer precision.
  n, b, *modes = plan
  span = t[-1]
  capacity = 60000 * rate * b * 30
  supplement = b * rate // 2
  allowed = w[0] <= (n - 2 + modes[0]) * rate + supplement
  cum = 0
  high = 0
  events = sorted({v * 6 for v in t} | {span * i for i in range(7)})
  for round_id in (0, 1):
    first = cum
    at = 1
    trace = []
    maximum = 0
    begin = cum
    for left, right in zip(events, events[1:]):
      while 6 * t[at] < right:
        at += 1
      k = left // span
      diff = w[at] - (n - 2 + modes[k]) * rate
      if diff > supplement:
        allowed = False
      if diff > 0:
        cum += 10 * diff * (right - left)
      else:
        cum = max(0, cum - 9 * min(-diff, supplement) * (right - left))
      maximum = max(maximum, cum)
      if right % span == 0:
        trace.append((begin, cum, maximum))
        begin = maximum = cum
    high = max(triple[-1] for triple in trace)
    if round_id and prefix is not None:
      q = prefix["scale"]
      check(
        [(v["begin"] * q, v["end"] * q, v["high"] * q) for v in prefix["path"]] == trace
        and prefix["capacity"] * q == capacity,
        "Instantaneous and contracted inventories disagree",
      )
  return allowed and first == cum and high <= capacity


def duty(material, out, label, row, engine):
  if row["current"] != "pass":
    return {}
  packet = read(out / "batch/release/parts" / row["subject_id"] / "packet.json")
  recipe = packet["profile"]["recipe"]
  p = recipe["study"]["rating_mw"]
  record = read(out / "projection/sources" / (driver.source_batch.key(grouped.name(label)) + ".json"))["audit"]
  curves = dict(zip(row["selected"], recipe["observed"]["waves"], strict=True))
  chosen = {
    name: packet["choices"][name]["plan"]
    for name in ("reference", "alternative", "initial", "conservation", "peak_only")
    if name in packet["choices"]
  }
  sets = [{key: True for key in chosen} for _ in range(2)]
  done = set()
  matched = 0
  edges = 0
  for run, details in record["reports"].items():
    for name, info in details["members"].items():
      if "trajectory" not in info:
        continue
      file = material / label / run / name
      check(seal(file) == info["seal"], "Changed raw sample")
      ticks, raw = original(file)
      dt = [b - a for a, b in zip(ticks, ticks[1:])]
      mw = [-(-v // 1000) for v in raw]
      code = fingerprint([dt, mw])
      check(
        info["trajectory"] == code
        and info["span_ms"] == ticks[-1]
        and info["energy_nj"] == sum(v * t for v, t in zip(raw[1:], dt, strict=True)),
        "Independent meter discrepancy",
      )
      matched += 1
      if code not in done:
        for key, plan in chosen.items():
          prefix = engine.kernel.profile(recipe["study"], plan, curves[code]) if code in curves else None
          sets[0][key] &= scan(ticks, mw, p, plan, prefix)
        done.add(code)
      for key, plan in chosen.items():
        sets[1][key] &= scan(ticks, raw, p * 1000, plan, None)
      edges += len(dt)
  check(done == set(row["trace_ids"]) and set(curves) <= done, "Incomplete source audit")
  for k, v in sets[0].items():
    check(v == (packet["controls"][k]["status"] == "pass") and (not v or sets[1][k]), "Unjustified control admission")
  return dict(
    decoded=matched,
    observations=len(done),
    steps=edges,
    rounded=sets[0],
    raw=sets[1],
    differences=[k for k in chosen if sets[0][k] != sets[1][k]],
  )


def stats(values):
  if not values:
    return None
  return dict(
    n=len(values),
    min_ms=min(values),
    median_ms=round(median(values), 4),
    max_ms=max(values),
    sum_ms=round(sum(values), 4),
  )


def sweep(work, code, record, out, engine=driver, version=RATING):
  src = work / "inputs" / code
  grouped.trusted(engine, src, out, record["content"])
  rows = record["groups"]
  ordered = sorted(rows, key=lambda k: fingerprint(["texsys/power/20/append", code, k]))
  items = {}
  prior = None
  forms = set()
  seen = 0
  with TemporaryDirectory(dir=work) as tmp:
    dest = Path(tmp)
    staged = dest / "stream"
    for i, name in enumerate(ordered):
      new = dest / str(i)
      start = perf_counter()
      shutil.copytree(src / name, staged / name, symlinks=True)
      materialized = perf_counter()
      receipt = grouped.build(engine, staged, new, version, prior)
      end = perf_counter()
      timing = read(new / "timing.json")
      batch = read(new / "batch/timing.json") if (new / "batch").exists() else {}
      check(receipt["cached"] == i and len(batch.get("cached", [])) == seen, "Inexact source reuse")
      item = rows[name]
      stage = read(new / "projection/report.json")["sources"][grouped.name(name)]
      check(stage["status"] == item["current"] and stage["raw"] == item["source"], "Incremental admission drift")
      previous = len(forms)
      if item["current"] == "pass":
        forms.add(item["form"])
      check(receipt["classes"] == len(forms), "Decision classes lost")
      before = prior
      prior = new, receipt["content"]
      if before:
        shutil.rmtree(before[0])
      items[name] = dict(
        pool=i + 1,
        sources_reused=i,
        projections_reused=seen,
        published=len(forms) - previous,
        status=stage["status"],
        seal=receipt["content"],
        copy_ms=round((materialized - start) * 1000, 4),
        increment_ms=round((end - materialized) * 1000, 4),
        extraction_ms=timing["sources"][grouped.name(name)]["ms"],
        compile_ms=receipt["total_ms"],
        harbor_ms=batch.get("harbor_ms"),
        native=duty(src, out, name, item, engine),
      )
      seen += len(stage["objects"])
      if not (i + 1) % 10:
        print(code, i + 1, len(forms), flush=True)
    check(prior and prior[1] == record["content"], "Cached and cold results diverge")
  grouped.trusted(engine, src, out, record["content"])
  return items


def main(work, root, pin, dest, engine=driver, version=RATING):
  check(seal(root / "study.json") == pin, "Unpinned intake")
  study = read(root / "study.json")
  check(study["engine"] == version, "Wrong evaluation policy")
  records = {}
  for code, item in study["releases"].items():
    if not item["groups"]:
      continue
    group = sweep(work, code, item, root / code, engine, version)
    print(code, len(group), stats([v["increment_ms"] for v in group.values()]), flush=True)
    records[code] = group
  all_entries = [v for parts in records.values() for v in parts.values()]
  accepted = [k for k in all_entries if k["native"]]
  check(
    len(all_entries) == study["summary"]["groups"] and len(accepted) == study["summary"]["verified"],
    "Incomplete replay",
  )
  summary = {k: stats([v[k] for v in all_entries]) for k in ("copy_ms", "increment_ms", "extraction_ms", "compile_ms")}
  summary.update(
    qualified_ms=stats([v["increment_ms"] for v in accepted]),
    raw_readings=sum(v["native"]["steps"] + v["native"]["decoded"] for v in accepted),
    inputs_avoided=sum(v["sources_reused"] for v in all_entries),
    projections_reused=sum(v["projections_reused"] for v in all_entries),
    controls=sum(len(v["native"]["raw"]) for v in accepted),
    changed=dict(Counter(x for v in accepted for x in v["native"]["differences"])),
    human_seconds=None,
  )
  print(
    save(
      dest,
      dict(
        format="texsys.power.insertion/1", publication=pin, test=seal(Path(__file__)), summary=summary, groups=records
      ),
    ),
    summary,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("folder")
  p.add_argument("pin")
  p.add_argument("outfile")
  args = p.parse_args()
  home = args.work.resolve()
  main(home, home / args.folder, args.pin, home / args.outfile)
