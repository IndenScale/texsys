"""Verify the pinned audit and distinguish exact action domains from the ordering of structural restrictions."""

from argparse import ArgumentParser
from collections import defaultdict, Counter
from itertools import combinations
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_archive as arc  # noqa:E402
from decision_archive import check, encode, sealed, pin, digest, loads, emit  # noqa:E402
import decision_scores as scores  # noqa:E402
import decision_suite as suite  # noqa:E402

STORE = arc.EVIDENCE / "transfer-49"
RECEIPTS = {
  "auxiliary/dev-timing.json": "sha256:14cb60c16d59206a9357c8f42c1eb9283c07fd14e43c0e71ec78c76ce4b98056",
  "auxiliary/dev.json": "sha256:112efd8fd46c80db230bca8e9326f632ccbc5cf2593a217776501b9f96fcec28",
  "auxiliary/first-timing.json": "sha256:0d45bc5fe7e0b606f79ac99035868a4638465a7425a09c09be850b07d11c89fe",
  "auxiliary/first.json": "sha256:866ea68daff8afbfecb7009fba9b18e3d218678603b0555610e77148024fc14e",
  "auxiliary/method.json": "sha256:73717a5d070c3ec8c73828c4eddc6ffaca28c04897bafef905161735ce71b09f",
  "auxiliary/second-timing.json": "sha256:bf6616047f62c0c7047b268c5ac43cbb1442b8df4231d1d5b2685e91ea0e99b0",
  "auxiliary/second.json": "sha256:62c1df157ce4504f8da5d78360fcdb05f18d2df3bc318b72facdfe7b25aeaa64",
  "clearcut/archived-timing.json": "sha256:496c80c1cf42562d846d7f8cd1128fcb4748767bae872a3827fefdea517906a3",
  "clearcut/archived.json": "sha256:a412caf43bbb09f4474e4cf9ba0c2ec8d475aaea12002c3713114f4db631119d",
  "clearcut/dev-timing.json": "sha256:a15839dfaa32ede002479a9664752ec729c9dafe10e4a673d7b00af51d2f8711",
  "clearcut/dev.json": "sha256:4a521c53d634d88d549bad0c0f267d5313f5b14ba45e283ae3908485781a6c27",
  "clearcut/first-timing.json": "sha256:9e9086a595ea04673ed49bf36b57807563259d0beaa473e01f17c9379db64185",
  "clearcut/first.json": "sha256:d3e83a146b43b64642baaa9213125b113eb9db51e6c6c721780bb793cbbb2785",
  "clearcut/method.json": "sha256:455de3cd2b92e7f354df37c8979bd71cbed92bdfc17d1c4e05dda9d19d57a770",
  "clearcut/second-timing.json": "sha256:f744a95f6461b62c7aec2c4fcad457d39ed166a8fbc36a0bb1fba462b1185af1",
  "clearcut/second.json": "sha256:5fd919d0c0cb852774f6db48892d43de880905fee1b710e975ea0a63b196b1bf",
}


def record(key):
  return loads(sealed(STORE / key, RECEIPTS[key]).decode())


def feasible_points(t):
  f = t.rule["observed"]
  return {tuple(row[:3]): i for i, row in enumerate(f["coolers"], 1)}


def crossing(x, y):
  # A single real reversal or a tie broken between two common feasible designs
  # proves distinct preference orders. If none is found, return no conclusion.
  check(x.form != y.form and x.rule["study"] == y.rule["study"], "No distinct comparable tasks")
  a = feasible_points(x)
  b = feasible_points(y)
  for base in (1, 2, 3, 4):
    trials = []
    for key in sorted(a.keys() & b.keys()):
      for model in range(1, 5):
        for count in range(1, 49):
          rest = [1, base, 1, base, 1, model, count]
          left = {"plan": [a[key], *rest]}
          right = {"plan": [b[key], *rest]}
          aa = arc.coupled_bound.calculate(x.rule, left)
          bb = arc.coupled_bound.calculate(y.rule, right)
          if aa and bb:
            trials.append((aa, bb, left, right))
    trials.sort(key=lambda t: (t[0], t[1]))
    for u, v in zip(trials, trials[1:]):
      if (u[0] < v[0]) != (u[1] < v[1]):
        outcome = []
        for task, i in ((x, 0), (y, 1)):
          judgments = [task.grade(z[i + 2]) for z in (u, v)]
          check(
            all(j["status"] == "pass" for j in judgments) and [j["value"] for j in judgments] == [u[i], v[i]],
            "Failed preference witness",
          )
          outcome.append(dict(contract=task.profile["digest"], class_id=task.form, task=task.name, grades=judgments))
        return outcome
  return None


def same_domain(sets, root):
  reps = {}
  for phase, items in sets.items():
    for t in items:
      reps.setdefault(t["class_id"], (phase, t))
  cells = defaultdict(list)
  for k, (p, t) in reps.items():
    cells[t["restrictions"]["domain"]].append((p, k, t["task"]))
  issued = {}
  pairs = []
  for domain, keys in cells.items():
    for group in combinations(keys, 2):
      plans = []
      for phase, form, key in group:
        if phase not in issued:
          issued[phase] = arc.load_group(root, "auxiliary", phase)[0]
        task = issued[phase][key]
        task.verify()
        check(task.form == form, "Wrong collision class")
        plans.append(task)
      result = crossing(*plans)
      check(result, "Pair remains unresolved, withhold class count")
      pairs.append(dict(domain=domain, order_difference=result))
  return dict(feasible_domains=len(cells), confirmed=len(reps), same_feasible_different_order=pairs)


def replay_scopes(family, root, *, replay=False):
  sets = {}
  phase_data = {}
  ref = RECEIPTS[family + "/method.json"]
  check(pin(record(family + "/method.json")) == pin(suite.policy(family)), "Changed evaluator or decision method")
  for phase in arc.ORDER:
    if phase == "archived" and family != "clearcut":
      continue
    name = f"{family}/{phase}"
    doc = record(name + ".json")
    clock = record(name + "-timing.json")
    check(
      clock["result"] == RECEIPTS[name + ".json"]
      and doc["method"] == ref
      and not doc["product_release"]
      and not doc["model_calls"],
      "Detached scope",
    )
    if replay:
      data, _ = suite.audit(root, family, phase, ref)
      check(digest(encode(data)) == RECEIPTS[name + ".json"], "Archive re-evaluation differs")
    cases = doc["tasks"]
    check(cases.keys() == clock["cpu_s"].keys(), "Cost denominator changed")
    measured = {key: row["traces"] for key, row in cases.items() if row["traces"]}
    reasons = Counter()
    placeholders = Counter()
    if measured:
      path = arc.group_receipts(family, phase)[4]
      audited = arc.read(path + "/audit/review")["groups"][phase]["actions"]
      requests = arc.read(path + "/responses")["requests"]
      check(measured.keys() == audited.keys(), "Lost historical actions")
      for req in requests:
        mode = req["role"]
        task = req["task"]
        turn = measured[task][mode]["history"][req["index"] - 1]
        check(turn["response"] == req["response"] and turn["status"] == req["status"], "Different turn")
        if req["placeholder"]:
          placeholders[mode] += 1
        if req["index"] == 1 and turn["status"] == "protocol":
          reason = audited[task][mode]["history"][0]["reason"]
          reasons[
            mode
            + "/"
            + (
              "syntax"
              if reason.startswith("SyntaxError")
              else "missing_envelope"
              if reason.startswith("Submit design")
              else "parse"
              if reason.startswith("Expecting")
              else "other"
            )
          ] += 1
    sets[phase] = [dict(key=phase + "/" + key, task=key, **value) for key, value in sorted(cases.items())]
    phase_data[phase] = dict(
      **doc["evidence"],
      history=doc["history"],
      time_s=clock["total_s"],
      cpu_max_s=max(v for row in clock["cpu_s"].values() for v in row.values()),
      timing_failures=sum(score["timeout"] for item in cases.values() for score in item["choices"].values()),
      legacy_comparisons=sum(
        score.get("legacy_match", False) for row in cases.values() for score in row["choices"].values()
      ),
      first_protocol=reasons,
      placeholders=placeholders,
      observations=len(doc["observations"]),
    )
  aggregate = scores.review(family, sets)
  equivalence = (
    same_domain(sets, root)
    if family == "auxiliary"
    else dict(feasible_domains=aggregate["classes"], confirmed=aggregate["classes"])
  )
  check(
    equivalence["confirmed"] == aggregate["classes"]
    and all(p["representatives"] == aggregate["progression"][k]["all"] for k, p in phase_data.items()),
    "Class identity mismatch",
  )
  return dict(**aggregate, phase=phase_data, equivalence=equivalence)


def report(root, *, replay=False):
  return dict(
    format="texsys.decision.report/1",
    sources=RECEIPTS,
    model_calls=0,
    product_release=False,
    code={Path(p).name: digest(Path(p).read_bytes()) for p in (__file__, scores.__file__)},
    families={family: replay_scopes(family, root, replay=replay) for family in arc.ENGINES},
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("--packages", type=Path, default=arc.ROOT / "build/engineering")
  p.add_argument("--replay", action="store_true")
  p.add_argument("--write", type=Path)
  p.add_argument("--expect")
  a = p.parse_args()
  data = report(a.packages.resolve(), replay=a.replay)
  receipt = digest(encode(data))
  if a.expect:
    check(receipt == a.expect and sealed(STORE / "results.json", a.expect) == encode(data), "Published totals differ")
  if a.write:
    emit(a.write, data)
  print(
    receipt,
    {
      k: dict(
        exact=d["classes"], new=d["tables"]["unseen"]["classes"], strategies=d["tables"]["held"]["orders_outside_prior"]
      )
      for k, d in data["families"].items()
    },
  )
