"""Re-evaluate every export variant offline. Support a separate pass over files saved through Google Chrome."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import review_export as audit  # noqa:E402
from review_export import x, index, load, check, verify  # noqa:E402


def export_records(folder):
  log = load(folder / "audit.json")
  check(not log["problems"] and log["data"] == index.DATA and len(log["layouts"]) >= 9, "Incomplete interaction run")
  cases = {k: v for k, v in log["exports"].items() if k.startswith("case-")}
  paths = sorted((folder / "exports").glob("*.json"))
  check(cases and {path.stem: x.file_sha(path) for path in paths} == cases, "Unaccounted download")
  for path in paths:
    yield load(path, max_bytes=512 * 1024)


def corrupt(record):
  yield "self_report", dict(record, status="pass")
  yield "engine", dict(record, engine=None)
  yield "source_label", dict(record, source=dict(record["source"], label=record["source"]["label"] + "."))
  yield "source_location", dict(record, source=dict(record["source"], path="wrong"))
  yield "raw", dict(record, source=dict(record["source"], raw="sha256:" + "0" * 64))
  yield "library", dict(record, library=dict(record["library"], revision="HEAD"))
  if "choice" not in record:
    yield "unresolved", dict(record, source=dict(record["source"], status="pass"))
    yield "fabricated", dict(record, projection={"status": "pass"})
    return
  view = record["projection"]
  yield "plan", dict(record, projection=dict(view, plan=[view["plan"][0] + 1, *view["plan"][1:]]))
  yield "boolean", dict(record, projection=dict(view, plan=[True, *view["plan"][1:]]))
  yield "certificate", dict(record, certificate=dict(record["certificate"], proof={}))
  yield "observed", dict(record, profile=dict(record["profile"], recipe={}))
  yield "claim", dict(record, projection=dict(view, status="fail" if view["status"] == "pass" else "pass"))
  yield "merit", dict(record, choice=dict(record["choice"], merit=record["choice"]["decision"]))
  yield "missing_check", dict(record, projection=dict(view, checks=view["checks"][:-1]))
  yield "wrong_role", dict(record, key="uniform" if record["key"] != "uniform" else "initial")
  yield "reward", dict(record, projection=dict(view, rewards=dict(view["rewards"], efficiency=2)))
  key = "racks" if "racks" in view else "buses"
  forged = deepcopy(view)
  forged[key][0] = {"name": "A"}
  yield "physical_mapping", dict(record, projection=forged)


def rejected(action):
  try:
    action()
  except ValueError:
    return
  raise AssertionError("Alteration accepted")


def challenges(r, attacks, changed):
  for k, bad in corrupt(r):
    rejected(lambda: verify(bad))
    attacks[k] += 1
  if "profile" not in r:
    rejected(lambda: verify(r, {"plan": [0] * 6}))
    changed["no_contract"] += 1
    return
  for candidate, expected in (
    (None, "indeterminate"),
    ({}, "indeterminate"),
    ([], "error"),
    ({"plan": [0] * 6}, "fail"),
    ({"plan": r["projection"]["plan"], "status": "pass"}, "fail"),
    ({"plan": [False] * 6}, "fail"),
    ({"plan": r["certificate"]["proof"]["first"]}, "pass"),
  ):
    alt = verify(r, candidate)["alternate"]
    check(
      alt["decision"]["status"] == expected and (expected == "pass") == alt["merit"]["quality_available"],
      "Unexpected alternate decision",
    )
    changed[expected] += 1


def batch(material, all_expected):
  seen = {}
  states = Counter()
  attacks = Counter()
  changed = Counter()
  if all_expected:
    stream = index.all_records(index.catalogue(material))
  else:
    stream = export_records(material)
    with TemporaryDirectory() as tmp:
      path = Path(tmp) / "record"
      for body in (b'{"choice":{},"choice":{}}', b'{"plan":[NaN]}', b'{"cost":Infinity}', b"{", b"0" * 524289):
        path.write_bytes(body)
        rejected(lambda: load(path, max_bytes=512 * 1024))
        attacks["syntax_or_size"] += 1
  for r in stream:
    verified = verify(r)
    key = verified["record"]
    check(key not in seen, "Repeated case")
    seen[key] = x.fingerprint(verified)
    states[verified["status"]] += 1
    if not all_expected:
      challenges(r, attacks, changed)
    if len(seen) % 5000 == 0:
      print(len(seen), flush=True)
  if all_expected:
    check(len(seen) == len(audit.pins()[0]), "Missing variants")
  return dict(
    format="texsys.review.replay/1",
    index=audit.INDEX,
    program={p.name: x.file_sha(p) for p in (Path(audit.__file__), Path(index.__file__), Path(__file__))},
    input=x.file_sha(material if all_expected else material / "audit.json"),
    mode="catalogue" if all_expected else "downloads",
    records=len(seen),
    decisions=x.fingerprint(seen),
    outcomes=dict(states),
    rejected=dict(attacks),
    resubmitted=dict(changed),
  )


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("input", type=Path)
  p.add_argument("receipt", type=Path)
  p.add_argument("--all", action="store_true")
  args = p.parse_args()
  result = batch(args.input, args.all)
  dump = json.dumps(result, sort_keys=True, indent=2) + "\n"
  if not args.receipt.exists():
    with args.receipt.open("x") as f:
      f.write(dump)
  check(args.receipt.read_text() == dump, "Changed replay")
  print(result, flush=True)


if __name__ == "__main__":
  main()
