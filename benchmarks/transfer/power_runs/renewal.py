"""Verify preregistration of both source treatments before observing the second evaluation split."""

from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import supplement as ext  # noqa:E402
from measurements import POWER, check, read, save, seal, fingerprint, source_batch  # noqa:E402
import power_study as ps  # noqa:E402


def packet(root, phase):
  p = root / ("sum-" + phase)
  orig = ext.FIRST[phase]
  support = ext.CAPTURES[phase]
  path = p / "compiled/study.json"
  result = read(path)
  ext.inputs(root, phase, orig, support)
  check(
    result["baseline"] == orig
    and result["support"] == support
    and result["engine"] == ext.VERSION
    and result["method"] == seal(Path(ext.__file__)),
    "Unregistered calibration materials",
  )
  pins = {}
  for label, filename, source in (
    ("before", root / (phase + "-a-checked.json"), orig),
    ("after", p / "checked.json", seal(path)),
  ):
    control = read(filename)
    check(
      control["revision"] == seal(Path(ext.audit.__file__))
      and control["publication"] == source
      and control["changed_verdicts"] == 0
      and {k: set(v) for k, v in control["groups"].items()}
      == {k: set(v["groups"]) for k, v in result["releases"].items() if v["groups"]},
      "Calibration checks incomplete",
    )
    pins[label] = dict(publication=source, control=seal(filename))
  return dict(controls=pins, capture=support)


def version(root):
  base = ext.extra.PARENT
  ps.registration(root, base)
  check(fingerprint(source_batch.freeze(ext.refined)) == ext.VERSION, "Refined evaluator changed")
  sources = [
    HERE / item for item in ("renewal.py", "replication.md", "companions.py", "phase_boundary.py", "supplement.py")
  ]
  sources.extend(POWER / item for item in ("acquisition.py", "test_acquisition.py"))
  return dict(
    format="texsys.acquisition.study/1",
    first=base,
    engine=ext.VERSION,
    method={str(p.relative_to(HERE.parents[2])): seal(p) for p in sources},
    controls={k: packet(root, k) for k in ext.FIRST},
  )


def authorize(root, pin):
  record = root / "refinement.json"
  check(pin and seal(record) == pin and read(record) == version(root), "Changed replication")


def run(root, op, pin, expected):
  if op == "freeze":
    print(save(root / "refinement.json", version(root)), flush=True)
    return
  authorize(root, pin)
  step = "second"
  first = root / (step + "-a")
  if op == "baseline":
    ps.experiments.evaluate(root, step, first, sign=ext.extra.PARENT)
    return
  second = root / "sum-second"
  source = seal(first / "study.json")
  support = seal(root / "extra-second/companions.json")
  ps.collection(root, step, first, source, ext.extra.PARENT)
  if op == "augmented":
    ext.build(root, step, source, support, pin)
    return
  ext.inputs(root, step, source, support)
  study = second / "compiled/study.json"
  check(expected and seal(study) == expected, "Unknown release")
  current = read(study)
  check(
    current["registration"] == pin
    and current["baseline"] == source
    and current["support"] == support
    and current["method"] == seal(Path(ext.__file__)),
    "Different second materials",
  )
  ext.test(root, step, expected)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("op", choices=("freeze", "baseline", "augmented", "verify"))
  p.add_argument("--pin")
  p.add_argument("--expected")
  a = p.parse_args()
  run(a.work.resolve(), a.op, a.pin, a.expected)
