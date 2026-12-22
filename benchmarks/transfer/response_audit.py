"""Replay all turns with a second calculation and identify which relaxed requirements mistake a failed design for success."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[1] / "tools/environment_factory"
sys.path[:0] = [
  str(HERE),
  str(FACTORY / "time_series"),
  str(FACTORY / "annual"),
  str(FACTORY / "crossviews"),
  str(FACTORY / "device_tree"),
]
import series_paths as lib  # noqa:E402
from series_paths import check, fingerprint, file_sha  # noqa:E402
import verified_runs as archive  # noqa:E402
from verified_runs import read, sign, paired  # noqa:E402
import annual_heat as heat  # noqa:E402
import fixture_faults  # noqa:E402


def thermal(rule, design):
  plan = design.get("plan") if type(design) is dict and set(design) == {"plan"} else None
  model = heat.service.formulation(rule)
  if (
    type(plan) is not list
    or len(plan) != len(model.upper)
    or any(type(x) is not int or not 0 <= x <= n for x, n in zip(plan, model.upper, strict=True))
  ):
    return dict(valid=False, why=["schema_or_domain"], exposed=[])
  failed = [t.code for t in model.limits if t.slack(plan) < 0]
  unit = heat.service.choices.dot(model.tariff, plan)
  exposed = []
  if failed:
    for kind, mode in [("ignore_motor", dict(pump_effect=False)), ("no_pue_margin", dict(pue_margin=False))]:
      if heat.service.formulation(rule, **mode).admits(plan):
        exposed.append(kind)
    groups = {name.split("/")[0] for name in failed}
    if len(groups) == 1:
      exposed.append("skip_" + next(iter(groups)))
    if not groups.intersection({"warm", "hot"}):
      exposed.append("only_service")
  return dict(valid=not failed, why=failed, exposed=exposed, value=unit if not failed else None)


def continuity(rule, design):
  contacts = rule["observed"]["sites"]
  plan = design.get("plan") if type(design) is dict and set(design) == {"plan"} else None
  limit = rule["study"]["frame_limit"]
  if type(plan) is not list or len(plan) != len(contacts) or not all(type(x) is int and 0 <= x < limit for x in plan):
    return dict(valid=False, why=["schema_or_domain"], exposed=[])
  collision = [
    sum(1 for j in range(i) if plan[j] == plan[i] and contacts[i][axis] == contacts[j][axis])
    for axis in (0, 1)
    for i in range(len(plan))
  ]
  failures = []
  if sum(collision[: len(plan)]):
    failures.append("row")
  if sum(collision[len(plan) :]):
    failures.append("column")
  exposed = ["only_count"] if failures else []
  if len(failures) == 1:
    exposed.append("skip_" + failures[0])
  return dict(valid=not failures, why=failures, exposed=exposed, value=len(set(plan)) if not failures else None)


def physical(rule, design):
  out = fixture_faults.simulate(rule["observed"], design)
  if "reason" in out:
    return dict(valid=False, why=[out["reason"]], exposed=[])
  layouts = out["layouts"]
  problems = []
  if any(not x["identifiable"] for x in layouts):
    problems.append("ambiguous")
  if any(x["strokes"] + x["changes"] > x["limit"] for x in layouts):
    problems.append("cycles")
  exposed = []
  if problems == ["ambiguous"]:
    exposed.append("only_cycles")
  if problems == ["cycles"] and all(x["strokes"] <= x["limit"] for x in layouts):
    exposed.append("ignore_changes")
  check(out["admitted"] == (not problems), "Contradictory fault simulation")
  return dict(valid=out["admitted"], why=problems, exposed=exposed, value=out["cost"] if not problems else None)


CHECKS = {"heat_service": thermal, "fixture": continuity, "indexed_head": physical}


def run(home, expected):
  path = home / "audit/review.json"
  check(file_sha(path) == expected, "Unregistered model review")
  report = read(path)
  models = [n for n in report["archives"] if n.startswith("transfer-")]
  check(len(models) == 1 and file_sha(home / "input.json") == report["inputs"], "Unknown source")
  name = models[0]
  raw = home / "model"
  with TemporaryDirectory(dir=home) as tmp:
    check(archive.pack(raw, Path(tmp) / name) == report["archives"][name], "Changed replies")
  check(file_sha(home / "audit" / name) == report["archives"][name]["archive"], "Archive changed")
  units = read(home / "input.json")["units"]
  tags = defaultdict(Counter)
  details = {}
  for phase, group in report["groups"].items():
    root = home / "audit/harbor" / phase / "primary/tasks"
    for task, scored in group["actions"].items():
      profile = read(root / task / "tests/contract.json")
      recipe = profile["recipe"]
      check(profile["digest"] == units[task]["contract"] and task not in details, "Wrong task binding")
      verify = CHECKS[recipe["family"]]
      record = details[task] = dict(form=units[task]["form"], roles={})
      for mode in paired.SLOTS:
        prior = scored[mode]
        model = read(raw / phase / mode / task / "result.json")
        check(len(prior["history"]) == len(model["turns"]) <= 3, "Incomplete trace")
        totals = tags[mode]
        totals["tasks"] += 1
        attempts = []
        instances = set()
        for i, (turn, stage) in enumerate(zip(model["turns"], prior["history"], strict=True), 1):
          totals["calls"] += 1
          totals["truncated"] += turn["finish"] == "length"
          check(turn["index"] == i and turn["status"] == stage["status"], "Mismatched answer")
          if turn["status"] == "protocol":
            totals["protocol"] += 1
            if "SyntaxError" in turn.get("error", ""):
              totals["syntax"] += 1
            attempts.append(dict(stage="protocol", ordinal=i))
            continue
          folder = raw / phase / mode / task / str(i)
          design = read(folder / "design.json")
          audit = read(folder / "checks.json")
          check(
            fingerprint(design) == turn["candidate"] == audit["candidate"]
            and stage["decision"] == audit["digest"]
            and audit["contract"] == profile["digest"],
            "Unbound decision",
          )
          result = verify(recipe, design)
          check(
            result["valid"] == bool(stage["rewards"]["reward"])
            and result.get("value") == stage["value"]
            and result["valid"] == (stage["status"] == "pass"),
            "Replay disagreement",
          )
          totals["judged"] += 1
          totals["repeated"] += turn["candidate"] in instances
          instances.add(turn["candidate"])
          totals["passed"] += result["valid"]
          totals["optimal"] += stage["rewards"]["at_bound"]
          totals["weak_pass"] += bool(result["exposed"])
          totals.update("weakened_" + r for r in result["exposed"])
          totals.update("failed_" + r for r in result["why"])
          attempts.append(
            dict(ordinal=i, decision=audit["digest"], candidate=turn["candidate"], stage=audit["status"], **result)
          )
        totals["no_design"] += not instances
        totals["improved"] += attempts[-1]["stage"] == "pass" and any(t["stage"] == "fail" for t in attempts[:-1])
        totals["after_protocol"] += attempts[-1]["stage"] == "pass" and any(
          t["stage"] == "protocol" for t in attempts[:-1]
        )
        check(prior["rewards"]["reward"] == int(attempts[-1]["stage"] == "pass"), "Last accepted turn changed")
        record["roles"][mode] = attempts
  check(
    details.keys() == {k for k, v in units.items() if v["representative"] == k} and file_sha(path) == expected,
    "Missing release",
  )
  methods = [
    Path(__file__),
    Path(archive.__file__),
    Path(heat.service.__file__),
    Path(heat.service.choices.__file__),
    Path(fixture_faults.__file__),
  ]
  return dict(
    format="texsys.responses/1",
    input=expected,
    account=dict(tags),
    details=details,
    methods={str(p.relative_to(lib.ROOT)): file_sha(p) for p in methods},
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("trial", type=Path)
  p.add_argument("expected")
  a = p.parse_args()
  location = a.trial.resolve()
  review = run(location, a.expected)
  print(sign(location / "responses.json", review), review["account"])
