"""Re-run the exact same raw boards with an outer budget longer than both KiCad operations combined."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pairing import vw, BRIDGE, check, signed, file_sha, digest, encode, sign, PHASES  # noqa:E402
import portable_views as reader  # noqa:E402

EARLIER = dict(
  dev="sha256:611695b1eb41f838e70d1b39ced90b251cf2cd9c586a58f8fb6faa4dda02f5c4",
  first="sha256:0e129ef3ddfed23f05245e0756e30d3d3486442cdf3f0b6c49ef0e67e015fa78",
  second="sha256:a14479a132bfc7707b9f961a0cec9a7757fe892a204db52440c5f61ef2819fa2",
)


def policy():
  return dict(
    reader=reader.identity(),
    first=EARLIER,
    reader_base=BRIDGE,
    program=file_sha(Path(__file__)),
    tests=file_sha(HERE / "test_budget.py"),
    comparison=file_sha(Path(vw.__file__)),
    protocol=file_sha(HERE / "resource.md"),
  )


def scope(path, row):
  if row["status"] != "pass":
    return dict(status=row["status"], reason=row.get("reason"))
  try:
    r = vw.footprint(row, (path / "positions.csv").read_bytes())
  except vw.Missing as e:
    return dict(status="indeterminate", reason=str(e))
  return dict(
    status="pass",
    positions=digest(encode(r["sites"])),
    count=len(r["sites"]),
    matrix=digest(encode(r["ends"])) if r["ends"] else None,
    unresolved=r["unresolved"],
  )


def run(w, phase, pin, n):
  rule = signed(w / "resource.json", pin)
  check(rule == policy() and signed(w / "method.json", BRIDGE) == rule["reader"]["reader"], "Changed reader")
  initial = signed(w / "boards" / (phase + ".json"), EARLIER[phase])
  index, files = reader.bridge.sources(w, phase)
  check(index == initial["links"] and files.keys() == initial["records"].keys(), "Changed batch")
  folder = w / "resource" / phase
  engine = digest(encode(rule["reader"]))

  def paired(k):
    older = w / "boards" / phase / k[7:]
    entry, before = reader.bridge.validate(older, k, BRIDGE)
    check(entry == initial["records"][k], "Changed initial receipt")
    rec, after = reader.acquire(folder, k, files[k], engine)
    left, right = scope(older, before), scope(folder / k[7:], after)
    prev = file_sha(older / "positions.csv") if (older / "positions.csv").is_file() else None
    data = dict(
      previous=left,
      current=right,
      again=rec,
      export_before=reader.exchange(before),
      csv_before=prev,
      unchanged=prev == rec["csv"],
      old_ms=entry["ms"],
    )
    if left != right or rec["exchange"] != data["export_before"]:
      print(k[:15], left["status"], right["status"], rec["exchange"], rec["ms"], flush=True)
    return k, data

  t = monotonic()
  queue = sorted(files, key=lambda k: (initial["records"][k]["status"] != "error", k))
  with ThreadPoolExecutor(n) as threads:
    items = {}
    for k, v in threads.map(paired, queue):
      items[k] = v
      if len(items) % 50 == 0:
        print(phase, len(items), round(monotonic() - t, 3), flush=True)
  duration = monotonic() - t
  check(policy() == rule and reader.bridge.sources(w, phase) == (index, files), "Changed inputs")
  counts = Counter()
  conflicts = []
  for k, v in items.items():
    a, b = v["previous"], v["current"]
    counts[a["status"] + "_" + b["status"]] += 1
    counts["csv_changed"] += int(not v["unchanged"])
    counts["after_" + v["again"]["exchange"]] += 1
    if a["status"] == "pass" and a != b:
      conflicts.append(k)
  key = sign(
    folder.with_suffix(".json"),
    dict(method=pin, phase=phase, earlier=EARLIER[phase], summary=dict(counts), conflicts=conflicts, records=items),
  )
  clock = folder.with_name(phase + "-clock.json")
  if not clock.exists():
    sign(clock, dict(receipt=key, seconds=round(duration, 5), workers=n))
  print(key, counts, len(conflicts), flush=True)
  check(not conflicts, "Position or wiring changed under repeated projection")


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["freeze", *PHASES])
  p.add_argument("--method")
  p.add_argument("--workers", type=int, choices=range(1, 5), default=3)
  a = p.parse_args()
  if a.phase == "freeze":
    print(sign(a.home / "resource.json", policy()))
  else:
    run(a.home.resolve(), a.phase, a.method, a.workers)
