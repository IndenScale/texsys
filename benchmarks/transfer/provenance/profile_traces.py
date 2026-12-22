"""Keep original topology warnings. Independently audit rings, DXF agreement and the usable manufacturing envelope."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import monotonic
import multiprocessing
import sys
import subprocess
import json
import importlib.metadata

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PLANT = ROOT / "tools/environment_factory"
SHELL = PLANT / "linkage"
sys.path[:0] = [str(HERE), str(SHELL)]
import verified_profile as vp  # noqa:E402
import shape_fixtures as controls  # noqa:E402
import native_profiles as bridge  # noqa:E402
from register_links import check, read, file_sha, sign, digest, encode  # noqa:E402

CXX = "sha256:c7f45f217598cab55bd51504bbce129844dc0a7d2894df79463cfa313050b882"
SOURCE = "https://raw.githubusercontent.com/KiCad/kicad-source-mirror/9.0.2/libs/kimath/src/geometry/shape_poly_set.cpp"


def method():
  tool = bridge.closure()
  files = [
    Path(__file__),
    PLANT / "flatstock/uv.lock",
    PLANT / "flatstock/pyproject.toml",
    PLANT / "flatstock/flat_paths.py",
    PLANT / "fixtures/fixture_paths.py",
    Path(vp.__file__),
    Path(controls.__file__),
    Path(vp.cf.__file__),
    Path(vp.cf.P.__file__),
  ]
  return dict(
    native=tool,
    reader=digest(encode(tool)),
    files={str(p.relative_to(ROOT)): file_sha(p) for p in files},
    versions={k: importlib.metadata.version(k) for k in ("ezdxf", "pyogrio", "pyclipper", "shapely", "numpy")},
  )


def calibrate(home):
  check(file_sha(home / "shape_poly_set.cpp") == CXX, "Unregistered reference")
  command = "podman run --rm --pull=never --network none --read-only --cap-drop=all --security-opt=no-new-privileges --memory 1000m --tmpfs /tmp:rw,size=96m -e HOME=/tmp -i a631b980993976a4247ab0c76b973811a497353f969aecbc0a40fb5460cd1aa5 uv run --offline --python /opt/kicad/bin/python --no-project python -B -".split()
  check(bridge.IMAGE in command, "Different native control")
  result = subprocess.run(
    command, input=Path(controls.__file__).read_bytes(), capture_output=True, timeout=70, check=True
  )
  v = json.loads(result.stdout)
  check(v["source"] == bridge.VERSION, "Different native system")
  history = []
  totals = Counter()
  for values, replay in zip(controls.shapes(), v["measurements"], strict=True):
    try:
      shape = vp.topology(values["rings"], 1)
      ok = True
    except vp.Outside:
      ok = False
    check(values["valid"] == ok, "Analytic polygon disagreement")
    if ok:
      check(shape.area == values["area"] == replay["area"], "Analytic area disagreement")
    status = "valid" if ok else "invalid"
    totals[status] += 1
    totals[status + ("_flag" if replay["crossing"] else "_clear")] += 1
    history.append(dict(truth=values, kicad=replay, verified=ok))
  return dict(
    format="texsys.topology.control/1", reference=SOURCE, ref=CXX, tools=method(), checks=history, summary=dict(totals)
  )


def projected(home, phase, pin, tool):
  src = home / "profiles" / (phase + ".json")
  check(file_sha(src) == pin, "Unsealed projection")
  raw = read(src)
  check(
    raw["phase"] == phase and raw["tool"] == tool["native"] and raw["engine"] == tool["reader"], "Native tool drift"
  )
  pool = read(home / "pool.json")
  check(
    file_sha(home / "before.json") == bridge.PREVIOUS
    and file_sha(home / "pool.json") == read(home / "before.json")["pool"],
    "Cohort changed",
  )
  paths, content = bridge.listing(home, pool, phase)
  check(paths == raw["paths"] and content.keys() == raw["records"].keys(), "Missing or duplicated observations")
  return raw


def verify(params):
  base, key, stamp, reader = params
  start = monotonic()
  folder = base / key[7:]
  check(read(folder / "observed.json") == stamp, "Observation changed")
  item = bridge.observation(folder, key, reader)
  if item["status"] != "pass":
    output = dict(status=item["status"], reason=item["reason"])
  else:
    try:
      output = vp.inspect(item, (folder / "edges.dxf").read_bytes())
    except Exception as e:
      output = dict(status="error", reason="geometry_" + type(e).__name__)
    output.update(
      warning=item["reported_intersection"],
      rings=len(item["holes"]) + 1,
      footprints=item["footprints"],
      layers=item["copper_layers"],
      thickness_nm=item["board_thickness_nm"],
    )
  return key, output, round((monotonic() - start) * 1000, 3)


def summarize(rows):
  ok = [k for k, v in rows.items() if v["status"] == "pass"]
  return dict(
    total=len(rows),
    n_projected=sum("warning" in v for v in rows.values()),
    checks=dict(Counter(r.get("reason", r["status"]) for r in rows.values())),
    flags=sum(v.get("warning", False) for v in rows.values()),
    confirmed=len(ok),
    with_flag=sum(rows[k]["warning"] for k in ok),
    without_openings=sum(rows[k]["rings"] == 1 for k in ok),
    different_masks=len({rows[k]["audit"]["contract"] for k in ok}),
  )


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["controls", "dev", "first", "second"])
  p.add_argument("--profiles")
  p.add_argument("--control")
  p.add_argument("--workers", type=int, choices=range(1, 11), default=6)
  a = p.parse_args()
  w = a.home.resolve()
  scope = a.phase
  path = w / "geometry" / "controls.json"
  control = calibrate(w)
  tool = control["tools"]
  if scope == "controls":
    print(control["summary"], sign(path, control))
    return
  check(file_sha(path) == a.control and read(path) == control, "Policy changed after synthetic controls")
  facts = projected(w, scope, a.profiles, tool)
  rows = {}
  times = {}
  t = monotonic()
  base = w / "profiles" / scope
  with ProcessPoolExecutor(max_workers=a.workers, mp_context=multiprocessing.get_context("spawn")) as pool:
    for k, r, ms in pool.map(verify, [(base, k, r, tool["reader"]) for k, r in facts["records"].items()], chunksize=3):
      rows[k] = r
      times[k] = ms
      if len(rows) % 100 == 0:
        print(scope, len(rows), round(monotonic() - t, 3), flush=True)
  elapsed = round(monotonic() - t, 4)
  check(projected(w, scope, a.profiles, method()) == facts, "Input drift")
  stats = summarize(rows)
  report = dict(
    format="texsys.topology.evidence/1",
    previous=bridge.PREVIOUS,
    phase=scope,
    control=a.control,
    native=a.profiles,
    records=rows,
    summary=stats,
  )
  receipt = sign(w / "geometry" / (scope + ".json"), report)
  sign(
    w / "geometry" / (scope + "-clock.json"),
    dict(phase=scope, profiles=a.profiles, verified=receipt, workers=a.workers, wall_seconds=elapsed, ms=times),
  )
  print(stats, receipt, elapsed, flush=True)


if __name__ == "__main__":
  main()
