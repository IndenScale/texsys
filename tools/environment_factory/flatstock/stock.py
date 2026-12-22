"""Compile separate flat cut parts to bounded machine-vision inspection problems."""

from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import flat_paths as local  # noqa: E402
import batches  # noqa: E402
import contours  # noqa: E402
import survey  # noqa: E402

kernel = survey.public
proof = survey.proof
observe = contours.observe
solve = survey.measure
packet = survey.packet
prompt = survey.prompt
SCOPE = dict(
  project="flatstock-imaging",
  version="11.0.0",
  title="Whole-aperture imaging with bounded displacement and synchronized travel",
  family="imaging",
)


def dependencies():
  files = ("flat_paths.py", "contours.py", "survey.py", "pyproject.toml", "uv.lock")
  return dict(
    core=local.lab.freeze(), reader={str((HOME / f).relative_to(local.ROOT)): local.file_sha(HOME / f) for f in files}
  )


def recipe(observed):
  return dict(family="imaging", field="flatstock", observed=observed, study=kernel.STUDY)


def equivalence(rule, measurement, certificate):
  # All orders of feasible stopping sets have the same cost function for the same timed machine.
  return local.fingerprint(dict(settings=rule["study"], minimal=certificate["solutions"]))


if __name__ == "__main__":
  raise SystemExit(batches.cli(sys.modules[__name__]))
