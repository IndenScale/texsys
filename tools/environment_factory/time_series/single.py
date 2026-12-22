"""Build sealed six-hour periodic studies from independent meter snapshots."""

from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import series_paths as local  # noqa: E402
import signals  # noqa: E402
import dispatch  # noqa: E402

kernel = dispatch.public
proof = dispatch.proof
observe = signals.observe
solve = dispatch.solve
packet = dispatch.packet
prompt = dispatch.prompt
SCOPE = dict(
  project="cyclic-demand",
  version="12.0.0",
  title="Periodic storage design with sample-level capacity constraints",
  family="cyclic",
)


def dependencies():
  names = "series_paths.py tabular.py native_time.py signals.py dispatch.py pyproject.toml uv.lock".split()
  return dict(
    core=local.dossier.freeze(),
    reader={str((HOME / f).relative_to(local.ROOT)): local.file_sha(HOME / f) for f in names},
  )


def recipe(observed):
  return dict(
    family="cyclic",
    field="plant",
    observed=observed,
    study=dict(kernel.STUDY, rating_w=kernel.rating(max(observed["duty_w"]))),
  )


def equivalence(rule, measurement, certificate):
  return local.fingerprint(dict(fees=rule["study"]["hourly_cost"], masks=certificate["masks"]))


if __name__ == "__main__":
  raise SystemExit(local.batches.cli(sys.modules[__name__]))
