"""Authorize an existing experiment only after re-reading all input, reviewing competing claims and replaying controls."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from time import perf_counter

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import regrade  # noqa: E402
from regrade import check, trusted, load, file_sha, write, discover, fingerprint, pipeline  # noqa: E402
from consistency import read as screen  # noqa: E402
from edition import check_one  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402


def freeze():
  return dict(
    format="texsys.notice.recheck/1",
    dependencies=regrade.freeze(),
    gate={n: file_sha(HOME / n) for n in ("admit.py", "consistency.py")},
  )


def check_input(unit, path, row):
  check(row["source"] == unit.signature, "Source mismatch")
  if unit.log:
    raise Outside("unexpected_observation")
  review = screen(unit.source.read())
  former = load(path / "claims.json")
  check(review["admission"]["previous"] == fingerprint(former), "First adjudication mismatch")
  approved = {}
  for family, case in row["decisions"].items():
    variant = "reserve" if family == "procure" else family
    result = review["claims"][variant]
    if result["status"] != "pass":
      approved[case["tag"]] = dict(status="indeterminate", blocker=result["reason"])
      continue
    check(result == former["claims"][variant], "Fact drift")
    job = load(path / (case["tag"] + ".json"))
    tag, profile, _, _, controls = job["job"]
    check(
      tag == case["tag"]
      and profile["digest"] == case["contract"]
      and profile["source"]["seal"] == unit.source.seal
      and all(profile["recipe"]["observed"][k] == v for k, v in result["observed"].items()),
      "Unattached decision",
    )
    trials = {}
    for role, proposal in job["choices"].items():
      hard, extra = check_one(profile, job["certificate"], proposal)
      check(hard["digest"] == controls[role]["digest"] and extra == job["decisions"][role], "Prior scoring changed")
      trials[role] = extra["digest"]
    approved[tag] = dict(status="pass", contract=profile["digest"], rechecked=trials)
  return dict(evidence=review["admission"], tasks=approved)


def screen_release(source, previous, receipt, pin):
  root = trusted(previous, receipt)
  version = freeze()
  check(pin and fingerprint(version) == pin, "Admission policy drift")
  units, entries = discover(source)
  check(entries == load(root / "inputs.json"), "Missing or altered documents")
  data = load(root / "report.json")
  check(set(units) == set(data["subjects"]), "Missing materials")
  decisions = {}
  allowed = []
  previous_tasks = set(data["tasks"])
  for key, unit in sorted(units.items()):
    row = data["subjects"][key]
    try:
      info = check_input(unit, root / "parts" / key, row)
    except Outside as exc:
      info = dict(blocker=str(exc), tasks={})
    accepted = [k for k, d in info["tasks"].items() if d["status"] == "pass"]
    allowed.extend(accepted)
    decisions[key] = dict(previous=row["status"], current="pass" if accepted else "indeterminate", **info)
  allowed = sorted(allowed)
  blocked = sorted(previous_tasks - set(allowed))
  complete = bool(allowed) and not blocked
  check(
    trusted(previous, receipt) == root and discover(source)[1] == entries and version == freeze(), "Revision changed"
  )
  body = dict(
    format="texsys.notice.release/1",
    policy=pin,
    version=version,
    previous=receipt,
    status="pass" if complete else "indeterminate",
    allow=allowed,
    blocked=blocked,
    review=decisions,
    release=receipt if complete else None,
    product_release=False,
  )
  return dict(body, digest=fingerprint(body))


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("mode", choices=["freeze", "verify", "review"])
  for name in ("source", "previous", "output"):
    cli.add_argument(name, type=Path, nargs="?")
  cli.add_argument("--receipt")
  cli.add_argument("--pin")
  cli.add_argument("--expect")
  args = cli.parse_args()
  if args.mode == "freeze":
    print(fingerprint(freeze()))
    raise SystemExit()
  if not all((args.source, args.previous, args.output, args.receipt, args.pin)):
    cli.error("Require source, previous review, output, receipt, and version")
  started = perf_counter()
  decision = screen_release(args.source.resolve(), args.previous.resolve(), args.receipt, args.pin)
  if args.mode == "review":
    write(args.output, decision)
  else:
    check(file_sha(args.output) == args.expect and decision == load(args.output), "Veto or release drift")
  print(
    decision["status"],
    len(decision["allow"]),
    len(decision["blocked"]),
    file_sha(args.output),
    pipeline.milliseconds(started),
  )
  raise SystemExit(0 if decision["status"] == "pass" else 3)
