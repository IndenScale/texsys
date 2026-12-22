"""Verify the historical Harbor control roles against the actual reviewed submissions."""

from argparse import ArgumentParser
from collections import Counter
from functools import lru_cache
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
  str(HERE.parent / "decisions"),
  str(HERE.parent / "reporting"),
  str(HERE.parents[2] / "tools/environment_factory/response_controls"),
]
import decision_archive as arc  # noqa:E402
import trials  # noqa:E402
import strategy_identity  # noqa:E402


def join_action(observed, original, graded, portfolio):
  if portfolio:
    candidate = original["candidate"]
    arc.check(
      observed["digest"] == original["decision"] and observed.get("candidate", candidate) == candidate,
      "Portfolio candidate differs",
    )
    fields = ("status", "rewards" if graded else "reward")
    arc.check(original["reward"] == (observed["status"] == "pass"), "Portfolio reward differs")
  else:
    fields = ("status", "decision", "merit", "rewards")
    candidate = observed["candidate"]
    found = [original[k] for k in ("choice", "candidate") if k in original]
    for value in found:
      arc.check((arc.pin(value) if value is not None else None) == candidate, "Plan differs from submitted digest")
  arc.check(all(trials.canonical(original[k]) == trials.canonical(observed[k]) for k in fields), "Outcome changed")
  return dict(observed, candidate=candidate)


@lru_cache(maxsize=4)
def receipt(file, expected):
  return trials.Evidence().read(file, expected)


def inspect(series, refs):
  info = {k: series[k] for k in ("version", "group", "receipt", "count", "graded", "tasks")}
  if "constant" not in series["roles"]:
    return dict(info, shape="absent", screen=False)
  v = series["version"]
  path = series["receipt"]
  pack = receipt(path, refs[path])
  group = series["group"]
  graded = series["graded"]
  portfolio = v == 18
  if portfolio:
    src = str(Path(path).with_name("actions.json"))
    upstream = receipt(src, pack["actions"])
    proposals = upstream["batches"][group]["actions"]
    rows = pack["groups"][group]["constant"]["verified"]
  else:
    src = str(Path(path).with_name("campaign.json" if v < 18 else "review.json"))
    arc.check(refs[src] == pack["pin"], "Detached action ledger")
    proposals = receipt(src, pack["pin"])["groups"][group]["actions"]
    rows = pack["groups"][group]["constant"]["results"]
  arc.check(
    rows.keys() == proposals.keys() and len(rows) == info["count"] and arc.pin(sorted(rows)) == info["tasks"],
    "Missing action",
  )
  stats, _ = trials.tally(rows, graded, compact=portfolio and graded)
  arc.check(stats == series["roles"]["constant"], "Role totals drifted")
  original = {k: d["constant"] for k, d in proposals.items()}
  complete = {k: join_action(z, original[k], graded, portfolio) for k, z in rows.items()}
  checked = sum(not portfolio and ("choice" in a or "candidate" in a) for a in original.values())
  arc.check(v == 9 or portfolio or checked == len(rows), "Missing plan")
  return dict(info, inputs=src, matched_payloads=checked, **strategy_identity.profile(complete, graded))


def audit():
  evidence = trials.Evidence()
  snapshot = evidence.read("reporting/summary.json", arc.ANCHOR)
  series = snapshot["trials"]["series"]
  arc.check(len({(r["receipt"], r["group"]) for r in series}) == len(series), "Series overlap")
  reports = [inspect(r, snapshot["inputs"]) for r in series]
  sizes = Counter(r["shape"] for r in reports)
  selections = Counter()
  for r in reports:
    selections[r["shape"]] += r["count"]
  visible = [r for r in reports if r["shape"] != "absent"]
  return dict(
    format="texsys.transfer.control-identity/1",
    snapshot=arc.ANCHOR,
    groups=dict(sizes),
    selections=dict(selections),
    repeated_digests=len({r["only"] for r in visible if r["shape"] == "identical"}),
    matched_payloads=sum(r["matched_payloads"] for r in visible),
    absent_submissions=sum(r["missing"] for r in visible),
    reviews=sum(r["screen"] for r in reports),
    rows=reports,
  )


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("--out", type=Path)
  cli.add_argument("--expect")
  args = cli.parse_args()
  result = audit()
  digest = arc.digest(arc.encode(result))
  arc.check(args.expect is None or args.expect == digest, "Different control ledger")
  if args.out:
    arc.emit(args.out, result)
  print(digest, {k: v for k, v in result.items() if k != "rows"})
