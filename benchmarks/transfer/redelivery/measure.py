"""Paired end-to-end restoration with full publication to fresh directories and independent inventory comparison."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import standard as before  # noqa:E402
from standard import roster, read, file_sha, seal, check, replay  # noqa:E402
from register import TOOLS  # noqa:E402

sys.path.insert(0, str(TOOLS / "redelivery"))
import selective  # noqa:E402

INITIAL = "sha256:9fc639d2b7e1aff1b383eeb444703d8331be405044dea23ef52586979bcdcf6f"


def programs():
  entries = [
    Path(__file__),
    Path(before.__file__),
    Path(roster.__file__),
    Path(replay.__file__),
    HERE / "protocol.md",
    TOOLS / "redelivery/rebuild.py",
    TOOLS / "redelivery/test_selective.py",
  ]
  return {str(p.relative_to(TOOLS.parents[1])): file_sha(p) for p in entries}


def check_previous(w, name, pin, group):
  path = w / "old" / (name + ".json")
  prev = read(path)
  check(
    prev["name"] == name
    and prev["roster"] == pin
    and prev["method"] == group["engine"]
    and prev["source"] == file_sha(Path(before.__file__))
    and prev["adapter"] == file_sha(Path(replay.__file__)),
    "Changed baseline",
  )
  check(
    prev["applied"].keys() == group["events"].keys()
    and (not group["materials"] or prev["cold"]["content"] == group["release"])
    and all(e["content"] == group["release"] for e in prev["applied"].values()),
    "Incomplete baseline",
  )
  return file_sha(path), prev


def reference(w, prefix, pin):
  path = w / (prefix + ".json")
  check(file_sha(path) == pin, "Cohort drift")
  d = read(path)["groups"]
  return {k: check_previous(w, k, pin, v)[0] for k, v in d.items()}


def method(w):
  return dict(
    format="texsys.redelivery.pair/1",
    groups=INITIAL,
    previous=reference(w, "groups", INITIAL),
    engine=selective.producer(),
    scripts=programs(),
  )


def run(w, policy, prefix, pin, name):
  file = w / "method.json"
  check(file_sha(file) == policy and read(file) == method(w), "Unregistered experiment")
  version = read(file)
  g, stamp, study = roster.admitted(w, (w / (prefix + ".json"), pin), name)
  old, baseline = check_previous(w, name, pin, study)
  if prefix == "groups":
    check(pin == INITIAL and old == version["previous"][name], "Changed trials")
  else:
    check(name in roster.NEW, "Invalid prospective case")
  measures = {}
  t = monotonic()
  for key, event in study["events"].items():
    with TemporaryDirectory(dir=w) as temp:
      root = Path(temp)
      pre = before.prior(g, event, root)
      check(pre[1] == baseline["applied"][key]["before"], "Unstable prior population")
      pair = {}
      for mode in event["order"]:
        if mode == "standard":
          result = replay.build(g, root / mode, pre)
        else:
          result = selective.build(
            g.driver, g.src, root / mode, g.engine, version["engine"], pre, expected=stamp["release"]
          )
        before.check_run(g, stamp, result, len(g.items) - len(event["removed"]))
        pair[mode] = result
      chosen = pair["selective"]
      check(
        chosen["retained"] + chosen["minted"] == study["classes"] and chosen["minted"] >= event["new"],
        "Missing representative",
      )
      snapshots = [selective.delta.harbor_pack.inventory(root / m / "release") for m in event["order"]]
      check(snapshots[0] == snapshots[1], "Publication mismatch")
      measures[key] = dict(
        before=pre[1],
        order=event["order"],
        members=len(snapshots[0]),
        inventory=roster.fingerprint(snapshots[0]),
        **pair,
      )
      print(name, len(measures), len(study["events"]), round(monotonic() - t, 3), flush=True)
  check(
    file_sha(file) == policy and read(file) == method(w) and file_sha(w / (prefix + ".json")) == pin, "Changed protocol"
  )
  report = dict(format="texsys.redelivery.cost/1", roster=pin, baseline=old, method=policy, group=name, events=measures)
  print(name, seal(w / "cost" / (name + ".json"), report), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("freeze", "groups", "unseen"))
  p.add_argument("--policy")
  p.add_argument("--pin")
  p.add_argument("--only", nargs="+")
  args = p.parse_args()
  w = args.home.resolve()
  if args.action == "freeze":
    print(seal(w / "method.json", method(w)))
  else:
    pin = INITIAL if args.action == "groups" else args.pin
    choices = reference(w, args.action, pin)
    for name in args.only or choices:
      check(name in choices, "Unknown batch")
      run(w, args.policy, args.action, pin, name)
