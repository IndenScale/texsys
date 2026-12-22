"""Cross-check each supplementary contract with the existing independent max-flow backend."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import augment as extra  # noqa:E402
import network_check as independent  # noqa:E402
from augment import check, read, file_sha, fingerprint, seal  # noqa:E402


def compare(rule, metrics):
  independent.judge.validate(rule)
  log = []
  for proposal, kind in independent.probes(rule, metrics):
    plan = list(proposal)
    short, weight = independent.totals(rule["observed"], plan)
    checks, score = independent.judge.assess(rule, plan)
    possible = not any(short)
    estimate = independent.proof.calculate(rule, {"plan": plan})
    check(
      all(r["status"] == "pass" for r in checks) == possible
      and (score["value"] if score else None) == estimate == (weight if possible else None)
      and (not possible or weight >= metrics["value"]),
      "Loss case or mass disagreement",
    )
    log.append([plan, kind, short, weight])
  return log


def review(w, phase, pin):
  root = w / "release/dualfeed"
  src = root / (phase + ".json")
  check(file_sha(src) == pin, "Wrong portfolio")
  doc = read(src)
  check(
    doc["phase"] == phase
    and doc["name"] == "dualfeed"
    and doc["method"] == file_sha(Path(extra.__file__))
    and doc["sensor"] == extra.SENSOR
    and file_sha(w / "readings" / (phase + ".json")) == doc["observed"],
    "Changed publication inputs",
  )
  seen = {}
  logs = {}
  counts = Counter()
  for tag, e in doc["group"]["entries"].items():
    if not e.get("task"):
      continue
    packet = read(root / phase / "batch/release/parts" / e["subject"] / "packet.json")
    rule = packet["profile"]["recipe"]
    check(
      packet["profile"]["digest"] == e["contract"]
      and fingerprint(rule["study"]) == independent.judge.TERMS[rule["observed"]["kind"]],
      "Different design basis",
    )
    key = fingerprint(rule)
    seen[tag] = key
    if key in logs:
      continue
    rows = compare(rule, e["metrics"])
    for _, _, short, _ in rows:
      counts["refused" if any(short) else "accepted"] += 1
      if any(short) and not short[0]:
        counts["only_after_loss"] += 1
    logs[key] = dict(witness=fingerprint(rows), samples=len(rows), blocked=sum(any(v[2]) for v in rows))
  check(file_sha(src) == pin, "Source changed")
  tools = {
    p.name: file_sha(p)
    for p in [
      Path(__file__),
      Path(independent.__file__),
      Path(independent.judge.__file__),
      Path(independent.proof.__file__),
      independent.PLATES,
      independent.compiler.capture.TOOLS / "time_series/uv.lock",
    ]
  }
  return dict(
    format="texsys.supplement.maxflow/1",
    release=pin,
    phase=phase,
    engine=independent.ortools.__version__,
    controls=tools,
    inputs=seen,
    rules=logs,
    counts=dict(counts),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=extra.STAGES)
  p.add_argument("pin")
  a = p.parse_args()
  result = review(a.home.resolve(), a.phase, a.pin)
  print(seal(a.home / "release/dualfeed" / (a.phase + "-review.json"), result), result["counts"], flush=True)
