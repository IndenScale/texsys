"""One release-level interface for pre-registered trial sets, including empty groups, packages and raw commitments."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import trial_set as tests  # noqa:E402
import answer_capture as answers  # noqa:E402
from cluster import check, read, seal, file_sha  # noqa:E402


def programs(adapter):
  return tests.programs([Path(__file__), Path(answers.__file__), Path(adapter.__file__), *adapter.sources()])


def method(adapter, home):
  group, body = adapter.reopen(home, "dev", adapter.DEV)
  return dict(
    format="texsys.model.issued/1",
    version=adapter.VERSION,
    dev=adapter.DEV,
    programs=programs(adapter),
    sample=adapter.SAMPLE,
    **tests.calibration(group, body),
  )


def load(adapter, home, pin):
  path = adapter.directory(home) / "study.json"
  check(pin and file_sha(path) == pin, "Missing study")
  plan = read(path)
  check(
    plan["version"] == adapter.VERSION
    and plan["dev"] == adapter.DEV
    and plan["programs"] == programs(adapter)
    and plan["sample"] == adapter.SAMPLE,
    "Different study",
  )
  return plan


def run(adapter):
  p = ArgumentParser(description=adapter.__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("freeze", "package", "inputs", "execute", "audit"))
  p.add_argument("--phase", choices=adapter.PHASES)
  p.add_argument("--policy")
  p.add_argument("--release")
  p.add_argument("--trial")
  a = p.parse_args()
  home = a.home.resolve()
  d = adapter.directory(home)
  if a.action == "freeze":
    print(seal(d / "study.json", method(adapter, home)), flush=True)
    return
  plan = load(adapter, home, a.policy)
  check(a.phase and a.release and (a.phase != "dev" or a.release == adapter.DEV), "Unpinned cohort")
  g, stamp = adapter.reopen(home, a.phase, a.release)
  check(g.engine == plan["engine"] == stamp["engine"], "Evaluator drift")
  phase = a.phase
  if not stamp["summary"]["classes"]:
    check(not stamp["summary"]["records"], "Missing class representatives")
    print("empty", flush=True)
    return
  if a.action == "package":
    tests.archive(tests.load_set(g, stamp, plan), g, stamp, "v" + adapter.VERSION + "-library-" + phase, d)
    return
  count = plan["sample"] if phase == "dev" else None
  study = tests.session(g, stamp, plan, a.policy, d, phase, adapter.fixed, adapter.VERSION, count)
  if a.action == "inputs":
    study.inputs()
  elif a.action == "execute":
    answers.retain(study, a.trial)
  elif a.action == "audit":
    answers.manifest(study, a.trial)
    study.audit(a.trial)
