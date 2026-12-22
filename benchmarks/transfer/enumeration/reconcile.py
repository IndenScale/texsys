"""Compare an independent ordered bitmap for every action and native duty with the sealed release."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import gzip
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[2]
LAB = HERE.parent
FACTORY = SOURCE / "tools/environment_factory"
sys.path[:0] = [
  str(FACTORY / "enumeration"),
  str(FACTORY / "channels"),
  str(LAB / "power_runs"),
  str(LAB / "recordings"),
]

import cycle  # noqa:E402
import channel_capture as ch  # noqa:E402
import separators  # noqa:E402
import recalibrate as baseline  # noqa:E402
import calibrate as rates  # noqa:E402
from measurements import check, seal, save, fingerprint, read, source_batch, grouped, CALIBRATION  # noqa:E402

PANELS = {
  "dev": "a7559b9e94e7e4a5877a6a7454715db5bc54dd351c7f99d6499dd30b9b7da073",
  "first": "d300f1e839bdb76de12f37dd2c7e978b5c8bb4bb8db64a217158e7bcbc792702",
  "second": "7c6a7904b45d9f5f4c5f8148f21b0805b1c07a15464b4c2ee22e4f268b342686",
  "archived": "0f5c273239587d85bae7aef68febbde152e2d0fcdd189b493209bde21adf922b",
}
SOURCE_ENGINE = "sha256:9a3b5a650a6805604328e2c24abb30bf694bc5e24ab0859ef8ddf54decf28bcd"


def paired(mat):
  rows = np.packbits(mat, axis=1, bitorder="little")
  return fingerprint([fingerprint(row.tolist()) for row in rows])


def summaries(mat):
  result = cycle.aggregate(mat)
  return dict(**result, pair_digest=paired(mat))


def witness():
  # Reassign non-common plans to another window without changing the intersection or total pass count.
  bits = np.zeros((2, cycle.N), dtype=np.bool_)
  bits[:, 1] = True
  bits[0, 12] = bits[1, 52] = True
  revised = bits[::-1]
  check(cycle.aggregate(bits) == cycle.aggregate(revised) and paired(bits) != paired(revised), "Invisible exchange")
  return dict(
    aggregate=cycle.aggregate(bits),
    same_count=True,
    switched=int((bits != revised).sum()),
    original=paired(bits),
    changed=paired(revised),
  )


def freeze(home):
  pins = {}
  for stage, bound in PANELS.items():
    f = home.parent / "channels22" / (stage + "-observed") / "compiled/study.json"
    check(seal(f) == "sha256:" + bound and read(f)["engine"] == SOURCE_ENGINE, "Different session generation")
    pins[stage] = seal(f)
  previous = home.parent / "power20/calibration-b.json"
  check(seal(previous) == CALIBRATION and read(previous)["new"] == baseline.NATIVE, "Different window judgement")
  check(fingerprint(source_batch.freeze(ch)) == SOURCE_ENGINE, "Different measurement compiler")
  extra = [Path(m.__file__) for m in (cycle, baseline, rates, separators)]
  extra.extend(
    [
      HERE / "protocol.md",
      Path(__file__),
      FACTORY / "enumeration/test_cycle.py",
      FACTORY / "time_series/uv.lock",
      FACTORY / "time_series/pyproject.toml",
    ]
  )
  return dict(
    format="texsys.cycle.protocol/1",
    panels=pins,
    windows=CALIBRATION,
    controls=witness(),
    numpy=np.__version__,
    software={str(p.relative_to(SOURCE)): seal(p) for p in extra},
  )


def validate(home, pin):
  file = home / "protocol.json"
  check(pin == seal(file) and fingerprint(freeze(home)) == fingerprint(read(file)), "Changed method")


def write_table(root, tag, mat):
  dest = root / (tag + ".bits.gz")
  data = np.packbits(mat, axis=1, bitorder="little").tobytes()
  check(len(data) == len(mat) * 504 and not dest.exists(), "Bad table dimensions or repeated source")
  with dest.open("xb") as file:
    with gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0, compresslevel=4) as g:
      g.write(data)
  check(gzip.decompress(dest.read_bytes()) == data, "Bit readback failed")
  return dict(file=dest.name, digest=seal(dest), bytes=dest.stat().st_size)


def settings(packet, capacity):
  s = packet["profile"]["recipe"]["study"]
  charge = s["rating_mw"]
  check(
    s
    == dict(
      modules=[3, 9],
      stores=[0, 8],
      hourly_cost=list(cycle.WEIGHTS),
      plant_cost=110,
      store_cost=18,
      unavailable=1,
      capacity_s=capacity,
      transfer_divisor=2,
      net_recovery_pct=90,
      rating_mw=charge,
      energy_units_per_joule=60000000,
    ),
    "Study changed",
  )
  return charge


def check_duty(mat, packet, raw, coverage):
  proof = packet["certificate"]["proof"]
  digest = summaries(mat)
  check(digest["members"] == coverage["members"] and coverage["plans"] == cycle.N, "Changed axes")
  return dict(
    source=raw,
    contract=packet["profile"]["digest"],
    matrix=digest["pair_digest"],
    stored=coverage["pair_digest"],
    same=digest["pair_digest"] == coverage["pair_digest"],
    matching_aggregate=all(digest[k] == coverage[k] for k in ("pairs", "feasible", "masks", "accepted_pairs"))
    and proof["value"] == digest["optimum"]
    and proof["masks"] == digest["masks"],
    checks={k: v for k, v in digest.items() if k not in ("masks", "pair_digest")},
  )


def fixed(home, folder):
  native = home.parent / "power20/grid-b"
  raw = home.parent / "telemetry12/originals"
  earlier = home.parent / "signals13/dev-b"
  manifest = read(home.parent / "power20/calibration-b.json")["records"]

  def validate():
    source_batch.trusted(baseline.bank, earlier, baseline.PREVIOUS, raw)
    return source_batch.trusted(baseline.grid, native, baseline.NATIVE, raw)

  projection = validate()
  files = read(projection / "report.json")["sources"]
  tasks = baseline.subject(native)
  records = {}
  check(tasks.keys() == manifest.keys(), "Changed observation inventory")
  for path, section in sorted(files.items()):
    table = {
      o["file"]: read(earlier / "projection/data" / o["file"]) for o in section["objects"] if o["admission"] == "pass"
    }
    if not table:
      continue

    def visit(members):
      for member in members:
        family = {
          k: v for k, v in table.items() if v["body"]["path"] == member.key and v["body"]["item"] == member.seal
        }
        if not family:
          continue
        by_key = {v["body"]["channel"]: k for k, v in family.items()}
        check(len(by_key) == len(family), "Ambiguous source")
        for data, channel in rates.source_duties(member, next(iter(family.values()))):
          if channel not in by_key:
            continue
          key = by_key.pop(channel)
          check(key not in records, "Duplicate channel")
          item = read(native / "projection/data" / key)
          body = item["body"]
          earlier_row = manifest[key]
          coverage = body["coverage"]
          check(
            coverage == earlier_row["summary"]
            and item["source"] == earlier_row["source"] == table[key]["source"]
            and body["channel"] == channel
            and body["item"] == member.seal,
            "Measurement source drift",
          )
          task = tasks[key]["task"]
          packet = baseline.pack(native, task)
          rate = settings(packet, 900)
          check(packet["profile"]["digest"] == earlier_row["new_contract"] and rate % 1000 == 0, "Altered channel")
          values, lines, step, _, _ = data
          check(all(int(x) == x for x in lines), "Noninteger index")
          mat = cycle.uniform(values, [int(x) for x in lines], int(step), rate // 1000)
          stats = check_duty(mat, packet, item["source"], coverage)
          records[key] = dict(**stats, bits=write_table(folder, key, mat), task=task)
          print(key, len(mat), stats["same"], stats["matching_aggregate"], flush=True)
        check(not by_key, "Partial channel readback")

    rates.visit(raw / path, visit)
  validate()
  check(records.keys() == tasks.keys(), "Missing windows")
  return records, dict(files=len(files), eligible_files=sum(v["status"] == "pass" for v in files.values()))


def capture(source, report, row, rate):
  rounded = {}
  exact = {}
  count = Counter()
  for run, details in report["reports"].items():
    for title, info in details["members"].items():
      if "trajectory" not in info:
        continue
      f = source / run / title
      check(seal(f) == info["seal"], "Changed session")
      time, values = separators.original(f)
      lengths = [b - a for a, b in zip(time, time[1:])]
      mw = [(v + 999) // 1000 for v in values]
      key = fingerprint([lengths, mw])
      check(
        key == info["trajectory"]
        and time[-1] == info["span_ms"]
        and sum(d * v for d, v in zip(lengths, values[1:], strict=True)) == info["energy_nj"],
        "Measurement replay failed",
      )
      count["files"] += 1
      count["samples"] += len(values)
      count["rounded"] += int(any(v % 1000 for v in values))
      if key not in rounded:
        rounded[key] = cycle.session(time, mw, rate)[0]
      identity = fingerprint([lengths, values])
      if identity not in exact:
        mat = cycle.session(time, values, rate * 1000)[0] if any(v % 1000 for v in values) else rounded[key].copy()
        exact[identity] = (key, mat)
  names = sorted(rounded)
  check(set(names) == set(row["trace_ids"]) and names, "Declared trajectories changed")
  reported = {}
  for key, mask in exact.values():
    reported[key] = mask if key not in reported else (reported[key] & mask)
  count.update(exact=len(exact), rounding_collisions=len(exact) - len(names))
  return names, np.stack([rounded[k] for k in names]), np.stack([reported[k] for k in names]), dict(count)


def difference(a, b):
  """Relative to the original reported precision. No tolerance may turn rejection into acceptance."""
  x = a.all(axis=0)
  y = b.all(axis=0)
  result = dict(
    extra_pair_pass=int((a & ~b).sum()),
    extra_pair_reject=int((b & ~a).sum()),
    extra_joint_pass=int((x & ~y).sum()),
    extra_joint_reject=int((y & ~x).sum()),
    affected=int((a != b).any(axis=1).sum()),
    changed_optimum=int(cycle.PRICE[x].min() != cycle.PRICE[y].min()),
  )
  examples = {}
  for label, table in (("extra_pass", a & ~b), ("extra_reject", b & ~a)):
    if table.any():
      i, j = map(int, np.unravel_index(table.argmax(), table.shape))
      examples[label] = dict(index=i, action=j, plan=list(cycle.ACTIONS[j]))
  return result, examples


def measured(home, part, folder):
  location = home.parent / "channels22" / (part + "-observed")
  details = read(location / "compiled/study.json")
  records = {}
  total = Counter()
  for name, group in details["releases"].items():
    total["publications"] += 1
    if not group["groups"]:
      continue
    raw = location / "inputs" / name
    box = location / "compiled" / name
    projection = grouped.trusted(ch, raw, box, group["content"])
    compiled = read(projection / "report.json")["sources"]
    check({grouped.name(k) for k in group["groups"]} == compiled.keys(), "Different system count")
    for key, row in group["groups"].items():
      total["groups"] += 1
      view = compiled[grouped.name(key)]
      if row["current"] != "pass":
        check(row["current"] == view["status"] == "indeterminate", "Unsupported system")
        total["blocked"] += 1
        continue
      (item,) = view["objects"]
      check(item["subject"] == row["subject_id"] and item["task"] == row["task"], "Submission mismatch")
      packet = read(box / "batch/release/parts" / item["subject"] / "packet.json")
      evidence = read(projection / "data" / item["file"])
      check(evidence["source"] == row["source"] and row["contract"] == packet["profile"]["digest"], "Source mismatch")
      coverage = evidence["body"]["coverage"]
      rate = settings(packet, 30)
      original = read(projection / "sources" / (source_batch.key(grouped.name(key)) + ".json"))["audit"]
      names, mat, reported, count = capture(raw / key, original, row, rate)
      check(coverage["keys"] == fingerprint(names), "Source order changed")
      info = check_duty(mat, packet, evidence["source"], coverage)
      label = name + "-" + key
      diffs, examples = difference(mat, reported)
      check(label not in records, "Duplicate material")
      records[label] = dict(
        **info,
        task=item["task"],
        units=count,
        delta=diffs,
        examples=examples,
        bits=write_table(folder, label, mat),
        instrument=write_table(folder, label + "-raw", reported),
        readings=paired(reported),
        wave_order=coverage["keys"],
      )
      total.update(count)
      total.update(diffs)
    grouped.trusted(ch, raw, box, group["content"])
    print(name, len(records), dict(total), flush=True)
  check(
    len(records) == details["summary"]["verified"] and total["groups"] == details["summary"]["groups"], "Coverage drift"
  )
  return records, dict(total)


def replay(home, part, pin):
  validate(home, pin)
  dest = home / part
  check(not dest.exists(), "Use an empty output")
  start = perf_counter()
  with TemporaryDirectory(dir=home) as tmp:
    outputs = Path(tmp) / "bits"
    outputs.mkdir()
    records, counters = fixed(home, outputs) if part == "grid" else measured(home, part, outputs)
    checks = Counter()
    for row in records.values():
      checks.update({k: row["checks"][k] for k in ("members", "pairs", "accepted_pairs", "feasible")})
      checks.update(same=int(row["same"]), aggregate=int(row["matching_aggregate"]), contracts=1)
    passed = checks["same"] == checks["aggregate"] == len(records) > 0 and not counters.get("extra_pair_pass", 0)
    doc = dict(
      format="texsys.cycle.checked/1",
      part=part,
      policy=pin,
      status="pass" if passed else "fail",
      counts=dict(checks),
      inputs=counters,
      results=records,
      human_seconds=None,
      new_products=0,
    )
    validate(home, pin)
    outputs.rename(dest)
  result = save(home / (part + ".json"), doc)
  print(result, dict(checks), doc["status"], flush=True)
  check(passed, "Ordered decision discrepancy")
  print(save(home / (part + "-timer.json"), dict(receipt=result, seconds=perf_counter() - start)))


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("job", choices=["freeze", "grid", *PANELS])
  parser.add_argument("--pin")
  a = parser.parse_args()
  home = a.home.resolve()
  if a.job == "freeze":
    print(save(home / "protocol.json", freeze(home)))
  else:
    replay(home, a.job, a.pin)
