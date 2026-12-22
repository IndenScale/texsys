"""Pin every route's own lockfile and run the existing offline compilers in separate interpreters."""

from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from specs import BASE, CATALOG, EQUIPMENT, HERE, LANES, ROOT  # noqa:E402

sys.path.insert(0, str(BASE / "time_series"))
import series_paths as lib  # noqa:E402
import partition  # noqa:E402
from intake import file_sha, write, checked_name  # noqa:E402
from texsys.strict_json import load  # noqa:E402

LOCK = HERE / "workers.lock.json"
COMPONENTS = (
  "runtime.py factory.py worker.py specs.py equip.py classify.py notice_text.py derive.py aggregate.py".split()
)
check = lib.check
fingerprint = lib.fingerprint


def child(name, request):
  project = BASE / LANES[name][0]
  with TemporaryDirectory() as scratch:
    req, resp = Path(scratch) / "request.json", Path(scratch) / "response.json"
    write(req, request)
    env = dict(
      os.environ,
      HARBOR_DISABLE_TELEMETRY="1",
      HARBOR_ALLOW_TELEMETRY="0",
      LITELLM_LOCAL_MODEL_COST_MAP="true",
      OPENBLAS_NUM_THREADS="1",
      OMP_NUM_THREADS="1",
      VECLIB_MAXIMUM_THREADS="1",
      NUMEXPR_NUM_THREADS="1",
    )
    for key in ("PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"):
      env.pop(key, None)
    try:
      p = subprocess.run(
        [
          "uv",
          "run",
          "--locked",
          "--offline",
          "--project",
          str(project),
          "python",
          "-I",
          "-B",
          str(HERE / "worker.py"),
          name,
          str(req),
          str(resp),
        ],
        env=env,
        cwd=ROOT,
        timeout=3600,
        capture_output=True,
      )
    except subprocess.TimeoutExpired as e:
      raise RuntimeError(name + " worker timed out") from e
    if p.returncode or not resp.exists():
      raise RuntimeError(
        f"{name} {request['action']} failed ({p.returncode}) " + p.stderr.decode(errors="replace")[-960:]
      )
    return load(resp, max_bytes=64 * 1024**2)


def create(path):
  with ThreadPoolExecutor(4) as pool:
    drivers = dict(zip(LANES, pool.map(lambda n: child(n, dict(action="lock")), LANES), strict=True))
  files = {}
  for driver in drivers.values():
    for k, v in driver["files"].items():
      check(files.setdefault(k, v) == v, "Workers disagree about dependencies")
  for project, _, _, _ in LANES.values():
    for name in ("pyproject.toml", "uv.lock"):
      src = BASE / project / name
      files[src.relative_to(ROOT).as_posix()] = file_sha(src)
  for p in [
    BASE / "delivery/partition.py",
    BASE / "delivery/material_sets.py",
    BASE / "delivery/source_batch.py",
    BASE / "time_series/series_paths.py",
    BASE / "inbox/sensing.py",
    ROOT / "benchmarks/transfer/evidence/native/bridge-v2.json",
  ]:
    files[p.relative_to(ROOT).as_posix()] = file_sha(p)
  obj = dict(
    format="texsys.portfolio.dependencies/1", engines={k: v["engine"] for k, v in drivers.items()}, files=files
  )
  if path.exists():
    check(load(path) == obj, "Use a new dependencies file for changed workers")
  else:
    write(path, obj)
  print(file_sha(path), len(files), obj["engines"])


def freeze():
  spec = load(LOCK)
  check(
    spec["format"] == "texsys.portfolio.dependencies/1" and set(spec["engines"]) == set(LANES), "Incomplete worker lock"
  )
  for path, h in spec["files"].items():
    p = ROOT / checked_name(path)
    check(p.resolve().is_relative_to(ROOT) and file_sha(p) == h, "Pinned dependency changed " + path)
  terms = {name: file_sha(HERE / name) for name in COMPONENTS}
  present = EQUIPMENT.is_file()
  if present:
    check(not EQUIPMENT.is_symlink() and file_sha(EQUIPMENT) == CATALOG, "Changed equipment inputs")
  return dict(
    format="texsys.portfolio/1",
    code=terms,
    dependencies=file_sha(LOCK),
    engines=spec["engines"],
    catalog=CATALOG if present else None,
    source_bytes=partition.TOTAL,
  )


if __name__ == "__main__":
  from argparse import ArgumentParser

  p = ArgumentParser(description="Measure the locked compilers on the development host")
  p.add_argument("dest", type=Path)
  create(p.parse_args().dest.absolute())
