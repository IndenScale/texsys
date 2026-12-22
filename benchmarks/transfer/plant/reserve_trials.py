"""Freeze and replay the same capacity, minimum unloading and reserve tests over every published cohort."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import plant_inputs as plants  # noqa:E402
from plant_inputs import study, check, read, file_sha, seal, STAGES  # noqa:E402
import trial_set as trials  # noqa:E402

DEV = "sha256:9a97fee7e6a50470d7b8dfc24cbe1478cb688b2cdeca44ade9f4701466489a90"
VERSION = "33-coldreserve"


def fixed(rule, common):
  options = rule["study"]["options"]
  demand = rule["observed"]["design_kw"]

  def propose(method):
    plan = []
    for q in demand:
      if q == 0:
        plan.extend([0, 0])
        continue
      choices = []
      for i, row in enumerate(options, 1):
        rating = row[0]
        if method == "rated":
          useful = rating
        else:
          useful = min(row[7], row[10]) - (row[1] * 160 + 685) // 686
        n = max(1, -(-q * 1000 // useful))
        if n > 48:
          continue
        fixed = (rating // 5 + 50000) * (n + 1)
        key = -rating if method == "largest" else fixed
        choices.append((key, i, n))
      plan.extend(min(choices)[1:] if choices else (0, 0))
    plan.append(4 if plan[0] == plan[2] != 0 else int(bool(plan[0])) + 2 * int(bool(plan[2])))
    return dict(plan=plan)

  return dict(constant=common, rated=propose("rated"), largest=propose("largest"), peak=propose("peak"))


def programs():
  return trials.programs(
    [
      Path(__file__),
      Path(plants.__file__),
      HERE / "protocol.md",
      HERE / "dispatch.md",
      HERE / "dispatch_reference.py",
      HERE / "cooling_balance.py",
      HERE / "read_scopes.py",
      HERE / "additional.tsv",
      HERE / "history/33.0.0.patch",
      study.HERE / "chiller_map.py",
      study.HERE / "test_plant_study.py",
    ]
  )


def sources(w, phase, root, pin, policy=None):
  f = root / (phase + ".json")
  check(pin and file_sha(f) == pin and (phase != "dev" or pin == DEV), "Unsigned cohort")
  card = read(f)
  check(
    card["phase"] == phase
    and card["engine"] == plants.ENGINE
    and card["previous"] == plants.sensor.BEFORE
    and card["program"] == file_sha(Path(plants.__file__))
    and card["policy"] == (None if phase == "dev" else policy),
    "Unregistered projection",
  )
  group, docs = plants.make(w, phase, root, card["observed"], card["group"]["engine"])
  check(plants.coverage(docs, card["group"]["entries"]) == card["coverage"], "Coverage drift")
  return group, card["group"]


def freeze(w, root):
  group, stamp = sources(w, "dev", root, DEV)
  data = read(root / "dev-reference.json")
  check(
    data["release"] == DEV
    and data["source"] == study.CATALOGUE
    and len(data["classes"]) == stamp["summary"]["classes"],
    "Unverified calibration scope",
  )
  check(
    all(
      c["admitted_only"]["n"] == 0
      for m in data["classes"].values()
      for backends in m["comparisons"].values()
      for c in backends.values()
    ),
    "Unexpected transfer failure",
  )
  return dict(
    format="texsys.coldreserve.policy/1",
    previous=plants.sensor.BEFORE,
    first=DEV,
    reader=plants.ENGINE,
    catalogue=study.CATALOGUE,
    programs=programs(),
    reference=file_sha(root / "dev-reference.json"),
    **trials.calibration(group, stamp),
  )


def frozen(root, pin):
  f = root / "method.json"
  check(pin and file_sha(f) == pin and file_sha(root / "dev.json") == DEV, "Different study")
  policy = read(f)
  check(
    policy["first"] == DEV
    and policy["programs"] == programs()
    and policy["reader"] == plants.ENGINE
    and policy["reference"] == file_sha(root / "dev-reference.json")
    and policy["catalogue"] == study.CATALOGUE
    and policy["engine"] == plants.traced.policy(plants.traced.Driver(study, [])),
    "Changed protocol",
  )
  return policy


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("freeze", "issue", "package", "inputs", "execute", "audit"))
  p.add_argument("--phase", choices=STAGES)
  p.add_argument("--policy")
  p.add_argument("--group")
  p.add_argument("--observed")
  p.add_argument("--trial")
  a = p.parse_args()
  w = a.home.resolve()
  root = w / "resilient"
  phase = a.phase
  if a.action == "freeze":
    print(seal(root / "method.json", freeze(w, root)), flush=True)
    return
  policy = frozen(root, a.policy)
  if a.action == "issue":
    check(phase in STAGES[1:] and (phase == "first" or (root / "first.json").exists()), "Wrong order")
    plants.issue(w, root, phase, a.observed, a.policy, policy["engine"])
    return
  group, body = sources(w, phase, root, a.group, a.policy)
  if not body["summary"]["classes"]:
    print("No eligible duty pairs", phase)
    return
  if a.action == "package":
    path = trials.load_set(group, body, policy)
    trials.archive(path, group, body, "v33-cooling-library-" + phase, root)
    return
  session = trials.session(group, body, policy, a.policy, w, phase, fixed, VERSION)
  if a.action == "inputs":
    session.inputs()
  elif a.action == "execute":
    session.execute(a.trial)
  elif a.action == "audit":
    session.audit(a.trial)


if __name__ == "__main__":
  main()
