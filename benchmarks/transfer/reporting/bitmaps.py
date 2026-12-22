"""Read back packed original-time verdicts independently of the numerical solver."""

from __future__ import annotations
from collections import Counter
from itertools import product
from pathlib import Path
import gzip
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import Evidence, canonical, demand, digest, identity  # noqa:E402

POLICY = "sha256:43b12e15c64c279769c2523e65aa20c3c1eb289d730502a7f1d4de37c311b410"
GROUPS = ("grid", "dev", "first", "second", "archived")
FEES = (10, 16, 32, 26, 17, 11)
COSTS = tuple(
  110 * n + 18 * b + sum(x * y for x, y in zip(flags, FEES, strict=True))
  for n, b, *flags in product(range(3, 10), range(9), *([range(2)] * 6))
)


def recheck(directory, asset, rows):
  path = directory / asset["file"]
  demand(
    path.parent == directory
    and path.name.endswith(".bits.gz")
    and not path.is_symlink()
    and path.stat().st_nlink == 1
    and path.stat().st_size == asset["bytes"]
    and digest(path.read_bytes()) == asset["digest"],
    "Decision file changed",
  )
  passed = 0
  joint = (1 << len(COSTS)) - 1
  pins = []
  with gzip.open(path, "rb") as stream:
    for _ in range(rows):
      buf = stream.read(504)
      demand(len(buf) == 504, "Truncated decision table")
      bits = int.from_bytes(buf, "little")
      passed += bits.bit_count()
      joint &= bits
      pins.append(digest(canonical(list(buf))))
    demand(stream.read(1) == b"", "Unexpected decision outside domain")
  feasible = [value for j, value in enumerate(COSTS) if (joint >> j) & 1]
  demand(feasible, "No common supply plan")
  return digest(canonical(pins)), dict(
    members=rows, pairs=rows * len(COSTS), accepted_pairs=passed, feasible=len(feasible), optimum=min(feasible)
  )


def verify(index, files=None):
  folder = "transfer-25/"
  method = index.read(folder + "protocol.json", POLICY)
  demand(
    method["controls"]["switched"] == 4 and method["controls"]["original"] != method["controls"]["changed"],
    "Missing sensitivity test",
  )
  sections = {}
  totals = Counter()
  inputs = Counter()
  assets = 0
  for part in GROUPS:
    src = folder + part + ".json"
    doc = index.read(src)
    runtime = index.read(folder + part + "-timer.json")
    demand(runtime["receipt"] == index.inputs[src] and runtime["seconds"] > 0, "Timing not bound")
    demand(
      doc["policy"] == POLICY and doc["part"] == part and doc["status"] == "pass" and doc["new_products"] == 0,
      "Invalid replay",
    )
    seen = set()
    stats = Counter()
    counts = Counter()
    for name, t in doc["results"].items():
      identity(t["contract"])
      identity(t["source"])
      demand(t["matrix"] == identity(t["stored"]) and t["matching_aggregate"] and t["same"], "Mismatched rows")
      m = t["checks"]
      demand(
        m["members"] * len(COSTS) == m["pairs"]
        and 0 < m["feasible"] <= len(COSTS)
        and m["feasible"] * m["members"] <= m["accepted_pairs"] <= m["pairs"]
        and m["optimum"] in COSTS,
        "Invalid packed counts",
      )
      maps = [("bits", ".bits.gz")]
      if part != "grid":
        maps.append(("instrument", "-raw.bits.gz"))
        demand(
          t["units"]["exact"] == m["members"]
          and t["units"]["rounded"] == 0
          and t["matrix"] == t["readings"]
          and not any(t["delta"].values()),
          "Unit conversion changed",
        )
        counts.update(t["units"])
      for label, end in maps:
        asset = t[label]
        demand(asset["file"] == name + end and asset["file"] not in seen, "Reassigned table")
        seen.add(asset["file"])
        if files:
          demand(recheck(files / part, asset, m["members"]) == (t["stored"], m), "Different decoded outcomes")
      stats.update({k: v for k, v in m.items() if k != "optimum"})
      stats.update(same=1, contracts=1, aggregate=1)
    if files:
      demand(
        not (files / part).is_symlink() and seen == {p.name for p in (files / part).iterdir()},
        "Unexpected decision files",
      )
    demand(dict(stats) == doc["counts"] and all(doc["inputs"][k] == v for k, v in counts.items()), "Aggregation drift")
    sections[part] = dict(counts=dict(stats), inputs=doc["inputs"], seconds=round(runtime["seconds"], 3))
    if part != "grid":
      totals.update(stats)
      inputs.update(doc["inputs"])
    assets += len(seen)
  demand(totals["contracts"] + inputs["blocked"] == inputs["groups"], "Dropped unresolved sessions")
  return dict(sections=sections, measured=dict(totals), sources=dict(inputs), packed=assets, switched=4)


if __name__ == "__main__":
  stats = verify(Evidence(), Path(sys.argv[1]) if len(sys.argv) > 1 else None)
  print(stats["measured"], stats["packed"], "files checked" if len(sys.argv) > 1 else "metadata only")
