"""Release and run board planning tasks on the same conditions across all source-held-out stages."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import panel_inputs as panels  # noqa:E402
from panel_inputs import study, check, read, file_sha, seal, STAGES  # noqa:E402
import trial_set as trials  # noqa:E402

DEV = "sha256:d93ea6813155799db0fb48fad7a59fbbe12509906bcb963de067c4760386be32"
SAMPLE = 32
VERSION = "32-twinpanel"


def fixed(rule, common):
  f = rule["observed"]
  m = f["cols"]
  n = len(f["rows"])
  shape = study.scan(tuple(f["rows"]))
  side = [0, 0, n, max(50, m * 5 + 12), max(50, n * 10 + 12)]
  rectangle = shape["box"][1:] if shape["box"] else side
  return dict(
    constant=common, box=dict(plan=rectangle), parallel=dict(plan=side), blind_sheet=dict(plan=[0, 0, 40, 580, 420])
  )


def programs():
  return trials.programs(
    [
      Path(__file__),
      Path(panels.__file__),
      HERE / "layout.md",
      HERE / "profile_traces.py",
      HERE / "native_profiles.py",
      study.HERE / "test_verified_profile.py",
      study.HERE / "test_panel_study.py",
    ]
  )


def sources(w, phase, root, pin, policy=None):
  f = root / (phase + ".json")
  check(pin and file_sha(f) == pin and (phase != "dev" or pin == DEV), "Unsigned cohort")
  card = read(f)
  check(
    card["phase"] == phase
    and card["control"] == panels.CONTROL
    and card["program"] == file_sha(Path(panels.__file__))
    and card["policy"] == (None if phase == "dev" else policy),
    "Unregistered extraction",
  )
  g, args = panels.make(w, phase, root, card["native"], card["geometry"], card["group"]["engine"], False)
  check(panels.projects_summary(*args, card["group"]["entries"]) == card["coverage"], "Coverage drift")
  return g, card["group"]


def freeze(w, root):
  g, stamp = sources(w, "dev", root, DEV)
  return dict(
    format="texsys.layout.policy/1",
    previous=panels.pcb.PREVIOUS,
    first=DEV,
    geometry=panels.CONTROL,
    programs=programs(),
    sample=SAMPLE,
    **trials.calibration(g, stamp),
  )


def frozen(root, pin):
  f = root / "method.json"
  check(pin and file_sha(f) == pin and file_sha(root / "dev.json") == DEV, "Different plan")
  policy = read(f)
  check(
    policy["first"] == DEV
    and policy["programs"] == programs()
    and policy["engine"] == panels.traced.policy(panels.traced.Driver(study, [])),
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
  p.add_argument("--native")
  p.add_argument("--observed")
  p.add_argument("--trial")
  a = p.parse_args()
  w = a.home.resolve()
  root = w / "sheets"
  phase = a.phase
  if a.action == "freeze":
    print(seal(root / "method.json", freeze(w, root)), flush=True)
    return
  policy = frozen(root, a.policy)
  if a.action == "issue":
    check(phase in STAGES[1:] and (phase == "first" or (root / "first.json").exists()), "Wrong order")
    panels.issue(w, root, phase, a.native, a.observed, a.policy, policy["engine"])
    return
  g, body = sources(w, phase, root, a.group, a.policy)
  if not body["summary"]["classes"]:
    print("No executable profiles", phase)
    return
  if a.action == "package":
    path = trials.load_set(g, body, policy)
    trials.archive(path, g, body, "v32-board-library-" + phase, root)
    return
  selected = policy["sample"] if phase == "dev" else None
  session = trials.session(g, body, policy, a.policy, w, phase, fixed, VERSION, selected)
  if a.action == "inputs":
    session.inputs()
  elif a.action == "execute":
    session.execute(a.trial)
  elif a.action == "audit":
    session.audit(a.trial)


if __name__ == "__main__":
  main()
