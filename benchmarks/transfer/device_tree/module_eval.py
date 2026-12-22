"""Compare public questions, re-score unchanged answers and issue full revised groups when inputs change."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import module_replay as rerun  # noqa:E402
from module_replay import check, read, sign, file_sha, fingerprint, groups, cb, original  # noqa:E402
import red_team as attacks  # noqa:E402

REPAIR = "sha256:45dcc9a398ed262baa6fb50ad8221a7478d233bb55f3bc83ec27a61e9eb347f8"
PINS = {
  "dev": dict(
    wiring="sha256:bdce40c2a4abc66a1a284128295e5cb5980cbd6185d5f26b8be3b8c729d6793e",
    fixture="sha256:5f7952c97209c478d4d879606abba00c7c8efe2aeba66b1362ef98a068690cf3",
  ),
  "first": dict(
    wiring="sha256:69e20daee4a893839530359fc8ed10317585416d2e09ba09cfe70d7b713acb7d",
    fixture="sha256:f367e59f3365f4a7461cb269bc4a919682b8b810a3edb952bff8e805bda50e8b",
  ),
  "second": dict(
    wiring="sha256:f9da74457937a04647ae3f0c76568b922ba6833e853b5423f808cbe0bc4319b3",
    fixture="sha256:10a8b7ce4399769c9c907db22f64c6d2b570d16fb065a37eb67636687552e551",
  ),
}


def load_scope(home, part, track, scope):
  key = part + "-" + track
  root = home / "west"
  path = root / ("study-" + key + ".json")
  check(file_sha(path) == PINS[part][track], "Unexpected module study")
  report = read(path)
  check(report["policy"] == REPAIR and report["part"] == part and report["track"] == track, "Unexpected study scope")
  source = original.source(home, part)
  evaluator, native = rerun.reader(home, part, track, "one", REPAIR, scope, report["assembly"][0])
  other, repeated = rerun.reader(home, part, track, "two", REPAIR, scope, report["assembly"][1])
  check(
    native["outputs"] == repeated["outputs"] and other.dependencies() == evaluator.dependencies(), "Cold readout drift"
  )
  groups.trusted(evaluator, source, root / key, report["stamp"])
  return evaluator, root / key / "batch/release"


def inspect(home, part, track, locked):
  evaluator, current = load_scope(home, part, track, locked)
  prior, _, folder = original.recover(home, part, track, rerun.PRIOR[part][track])
  old = folder / "batch/release"
  trials = original.trials
  anchors, originals = trials.packets(old)
  roster, revised = trials.packets(current)
  old_obs = trials.paired.register(old / "harbor/primary")["bindings"]
  current_obs = trials.paired.register(current / "harbor/primary")["bindings"]
  check(old_obs.keys() == originals.keys() and current_obs.keys() == revised.keys(), "Task membership mismatch")

  def members(release, collection):
    index = read(release.parents[1] / "projection/report.json")
    all_items = [o for row in index["sources"].values() for o in row["objects"] if o["task"]]
    mapping = {obj["member"]: obj["task"] for obj in all_items}
    check(
      len(mapping) == len(all_items) == len(collection) and set(mapping.values()) == collection.keys(),
      "Duplicate physical declaration",
    )
    return mapping

  old_key = members(old, anchors)
  revised_key = members(current, roster)
  check(old_key.keys() <= revised_key.keys(), "Previously active declaration missing")
  issued = {}
  for member, prior_name in old_key.items():
    name = revised_key[member]
    entry = anchors[prior_name]
    check(
      name in roster and all(entry[k] == roster[name][k] for k in ("observation", "form")),
      "Previous task lost or changed",
    )
    before = read(old / "parts" / entry["source"] / "packet.json")
    now = read(current / "parts" / roster[name]["source"] / "packet.json")
    check(fingerprint(before["profile"]["recipe"]) == fingerprint(now["profile"]["recipe"]), "Question changed")
    comparisons = Counter()
    for candidate in before["choices"].values():
      first, q1 = prior.judge(before["profile"], before["certificate"], candidate)
      second, q2 = evaluator.judge(now["profile"], now["certificate"], candidate)
      check(
        all(first[k] == second[k] for k in ("status", "candidate", "checks", "metrics", "quality", "reward"))
        and q1["rewards"] == q2["rewards"],
        "Control changed",
      )
      comparisons[second["status"]] += 1
    issued[member] = dict(
      old_task=prior_name,
      new_task=name,
      previous=entry["contract"],
      current=roster[name]["contract"],
      counts=dict(comparisons),
    )
  lookup = {info["observation"]: k for k, info in current_obs.items()}
  same = {k: lookup[v["observation"]] for k, v in old_obs.items() if v["observation"] in lookup}
  check(
    all(anchors[k]["form"] == roster[n]["form"] for k, n in same.items()), "Same visible data, changed decision set"
  )
  rerun_set = len(same) != len(current_obs) or len(same) != len(originals)
  faults = {}
  if track == "wiring":
    for group, trace in evaluator.trace.items():
      audit, _ = evaluator.read(group)
      for label, claim in audit["claims"].items():
        if "origins" in claim:
          outputs = {(b, s): x for (n, b, s), x in trace.items() if n == label}
          faults[label] = attacks.challenge(outputs, claim)
  return dict(
    prior=list(anchors),
    new=sorted(revised_key.keys() - old_key.keys()),
    assessed=issued,
    current={k: v["observation"] for k, v in current_obs.items()},
    same=same,
    resubmit=rerun_set,
    adversarial=faults,
  )


def bind(home):
  contract = rerun.lock(home)
  check(
    file_sha(home / "west/policy.json") == REPAIR
    and fingerprint(read(home / "west/policy.json")) == fingerprint(contract),
    "Incorrect inputs",
  )
  return contract


def compare(home, policy):
  studies = {}
  for phase in cb.STAGES:
    for task in original.ds.ENGINES:
      data = inspect(home, phase, task, policy)
      studies[phase + "-" + task] = data
      print(phase, task, len(data["new"]), len(data["same"]), data["resubmit"], flush=True)
  review = dict(
    format="texsys.device.release/1", plan=REPAIR, entry=file_sha(Path(__file__)), sources=PINS, studies=studies
  )
  print(sign(home / "west/questions.json", review))


def trial(home, policy, pin, phase, track):
  path = home / "west/questions.json"
  check(pin and file_sha(path) == pin, "Unregistered review")
  data = read(path)
  group = phase + "-" + track
  check(
    data["plan"] == REPAIR
    and data["entry"] == file_sha(Path(__file__))
    and data["sources"] == PINS
    and data["studies"][group]["resubmit"],
    "Only resubmit changed task collections",
  )
  evaluator, current = load_scope(home, phase, track, policy)
  previous = original.registration(home, rerun.REGISTER)
  details = dict(model=previous["registry"]["models"][track]["model"], baseline=previous["baseline"][track])
  strategy = original.fixed_wiring if track == "wiring" else original.fixed_geometry
  dest = home / ("trial-" + phase + "-revised-" + track)
  dest.mkdir(exist_ok=True)
  return original.trials.Evaluation(
    dest, phase, current, evaluator, strategy, details, pin, PINS[phase][track], "29r-" + track
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=["compare", "inputs", "execute", "audit"])
  p.add_argument("--part", choices=cb.STAGES)
  p.add_argument("--track", choices=original.ds.ENGINES)
  p.add_argument("--review")
  p.add_argument("--trial")
  a = p.parse_args()
  home = a.home.resolve()
  lock = bind(home)
  if a.action == "compare":
    compare(home, lock)
  else:
    session = trial(home, lock, a.review, a.part, a.track)
    if a.action == "inputs":
      session.inputs()
    elif a.action == "execute":
      session.execute(a.trial)
    else:
      session.audit(a.trial)
