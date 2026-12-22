"""Frozen raw-to-design pipeline. Route labels name capabilities, never sources or products."""

from pathlib import Path
import sys
import tomllib

HERE = Path(__file__).resolve().parent
APP = HERE.parent
BENCH = HERE.parents[2] / "benchmarks/transfer"
sys.path[:0] = [
  str(t)
  for t in (
    HERE,
    APP / "portfolio",
    APP / "registration",
    APP / "stock",
    APP / "observations",
    APP / "scoped",
    APP / "coupling",
    APP / "redelivery",
    BENCH / "registration",
    BENCH / "stock",
    BENCH / "provenance",
    BENCH / "schedules",
  )
]
import factory  # noqa:E402
import classify  # noqa:E402
import evidence_tiers as key_sites  # noqa:E402
import portable_views  # noqa:E402
import clearance_runs as sheets  # noqa:E402
import profile_traces as board  # noqa:E402
import cut_study  # noqa:E402
import visible_replay as pages  # noqa:E402
import route_claims as power  # noqa:E402
import cluster  # noqa:E402
from cluster import file_sha, fingerprint, check, traced, read  # noqa:E402

import connected as joint  # noqa:E402
import selective  # noqa:E402

ROOT = HERE.parents[2]
ROUTES = tomllib.loads((HERE / "paths.toml").read_text())
MODELS = dict(declared=key_sites.study, paired=key_sites.study, clearance=cut_study, **power.STUDIES, joint=joint.study)
PATHS = HERE / "readers.lock.json"

__all__ = [
  "ROOT",
  "ROUTES",
  "MODELS",
  "APP",
  "BENCH",
  "HERE",
  "key_sites",
  "portable_views",
  "board",
  "sheets",
  "pages",
  "power",
  "factory",
  "classify",
  "cluster",
  "file_sha",
  "fingerprint",
  "check",
  "traced",
  "joint",
  "selective",
  "read",
  "freeze",
  "dump",
  "register",
]


def dump(path, v):
  path.parent.mkdir(exist_ok=True, parents=True)
  with path.open("xb") as handle:
    handle.write(traced.lib.encode(v) + b"\n")
  return file_sha(path)


def registered_files():
  selected = set()
  roots = (APP, BENCH, ROOT / "src/texsys")
  for m in tuple(sys.modules.values()):
    src = getattr(m, "__file__", None)
    if not src:
      continue
    p = Path(src).resolve()
    if p.suffix != ".py" or not any(p.is_relative_to(r) for r in roots) or p.is_relative_to(HERE):
      continue
    if any(part.startswith(".") for part in p.relative_to(ROOT).parts):
      continue
    if p.name.startswith("test_"):
      continue
    selected.add(p)
  for folder in ("flatstock", "time_series", "collection"):
    for f in ("uv.lock", "pyproject.toml"):
      selected.add(APP / folder / f)
  for folder in ("observations", "inbox"):
    selected.update((APP / folder).glob("*.toml"))
  return {str(p.relative_to(ROOT)): file_sha(p) for p in sorted(selected)}


def register():
  paths = registered_files()
  check(len(paths) > 30, "Incomplete dependency closure")
  return dump(PATHS, paths)


def freeze():
  lock = read(PATHS)
  for filename, pin in lock.items():
    p = ROOT / filename
    check(p.resolve().is_relative_to(ROOT) and file_sha(p) == pin, "Reader dependency changed " + filename)
  targets = {x for v in ROUTES["dispatch"].values() for x in v}
  check(
    targets | ROUTES["requires"].keys() == MODELS.keys() and list(ROUTES["requires"].values()) == [list(power.STUDIES)],
    "Unsupported graph",
  )
  return dict(
    format="texsys.source.collection/1",
    version=ROUTES["version"],
    lock=file_sha(PATHS),
    code={
      p.name: file_sha(p) for p in [HERE / "paths.toml", *sorted(HERE.glob("*.py"))] if not p.name.startswith("test_")
    },
    portfolio=fingerprint(factory.freeze()),
    native=portable_views.identity(),
    profile=board.method(),
    visible=pages.method(),
    claims=power.path_pin(),
    engines={n: traced.policy(traced.Driver(s, [])) for n, s in MODELS.items()},
    joint=joint.engine(),
    delivery=selective.producer(),
  )


if __name__ == "__main__":
  import argparse

  a = argparse.ArgumentParser(description=__doc__)
  a.add_argument("--register", action="store_true")
  if a.parse_args().register:
    print(register())
  else:
    print(fingerprint(freeze()))
