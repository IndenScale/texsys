"""Replay the registered native outputs and compile two scoped keyboard tasks per directory when supported."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(HERE), str(FACTORY / "device_tree"), str(HERE.parent)]
import device_sources as ds  # noqa:E402
import compile_boards as cb  # noqa:E402
from device_sources import check, fingerprint, lib, groups, raw, indexed  # noqa:E402
import verified_runs as trials  # noqa:E402
from verified_runs import sign, read  # noqa:E402

file_sha = lib.file_sha
DEV = dict(
  wiring="sha256:8ae28d0dacf21a751a0d236887dddf79625a3d48d828f07ee525db99a770882e",
  fixture="sha256:28cce392f11190f90ca91cd4b59a881058109f603e9cd54fbcac2ed5cbe18fec",
)
TARGETS = [
  "sha256:c73217a96784806593bbd9feeeba286631fcb11efc3eee891bbb7267ee1a765a",
  "sha256:299b9f93827f900e1f1903468ae824c4532b35cd1fd773e5e159039a583292a6",
]


def source(home, part):
  return home / "originals" / part


def driver_for(home, part, track, tag, pin):
  directory = part + "-" + tag
  receipt, values = cb.verified(home, part, directory, pin)
  entries = read(home / directory / "plan.json")["groups"]
  registry = cb.ledger.verify(home, cb.COHORT)
  return ds.Reading(track, cb.snapshot(home), registry, entries, receipt, values), receipt


def configuration(home):
  methods = [
    Path(__file__),
    Path(trials.__file__),
    HERE / "method.md",
    HERE / "red_team.py",
    HERE.parent / "intake/shipment.py",
    FACTORY / "device_tree/test_resolve.py",
    FACTORY / "crossviews/paired_input.py",
    FACTORY / "assemblies/window.py",
    FACTORY / "assemblies/optimize.py",
  ]
  controls = {}
  for track, (evaluator, _) in ds.ENGINES.items():
    stored = ds.Reading(track, cb.snapshot(home), {"records": {}}, {}, {"entries": {}}, {})
    controls[track] = dict(engine=fingerprint(raw.freeze(stored)), model=trials.paired.settings(evaluator.proof))
  return dict(
    format="texsys.zmk.policy/1",
    native=cb.snapshot(home),
    models=controls,
    assets={p.relative_to(lib.ROOT).as_posix(): file_sha(p) for p in methods},
    calibration=DEV,
    compiled=TARGETS,
  )


def freeze(home):
  spec = configuration(home)
  baselines = {}
  for track, stamp in DEV.items():
    evaluator, initial = driver_for(home, "dev", track, "compiled", TARGETS[0])
    again, second = driver_for(home, "dev", track, "repeat", TARGETS[1])
    check(initial["outputs"] == second["outputs"] and raw.freeze(evaluator) == raw.freeze(again), "Dev evidence drift")
    pilot = home / ("test-" + track + "-a")
    if not pilot.exists():
      groups.build(evaluator, source(home, "dev"), pilot)
    groups.trusted(again, source(home, "dev"), pilot, stamp)
    baselines[track] = trials.common(pilot / "batch/release")
  value = dict(registry=spec, baseline=baselines)
  print(sign(home / "method.json", value), flush=True)


def registration(home, stamp):
  path = home / "method.json"
  check(stamp and file_sha(path) == stamp, "Expected signed methodology")
  policy = read(path)
  check(fingerprint(configuration(home)) == fingerprint(policy["registry"]), "Changed toolchain")
  return policy


def fixed_wiring(rule, control):
  o = rule["observed"]
  slots = rule["study"]["frame_limit"]
  sites = o["sites"]
  schedule = []
  used = {}
  for r, c in sites:
    a = used.setdefault(("row", r), set())
    b = used.setdefault(("col", c), set())
    k = next(i for i in range(len(sites) + 1) if i not in a and i not in b)
    a.add(k)
    b.add(k)
    schedule.append(k)
  return dict(
    constant=control,
    diagonal=dict(plan=[(r + c) % slots for r, c in sites]),
    greedy=dict(plan=schedule),
    successive=dict(plan=[i % slots for i in range(len(sites))]),
  )


def fixed_geometry(rule, control):
  o = rule["observed"]
  options = []
  for v in indexed.proof.SETTINGS:
    plan = list(v)
    for keys in o["variants"]:
      busy = set()
      pairs = []
      for indices, commands in indexed.paths(keys, o["ticks_per_u"], v):
        if busy.isdisjoint(indices):
          busy.update(indices)
          pairs.append(commands)
      plan.append(indexed.ordered(pairs))
    cost = indexed.proof.calculate(rule, dict(plan=plan))
    if cost:
      options.append((cost, plan))
  fallback = [8, 0, 0, *([] for _ in o["variants"])]
  return dict(constant=control, greedy=dict(plan=min(options)[1] if options else fallback))


def target(home, part, track):
  return home / ("run-" + part + "-" + track)


def materialize(home, part, track, pins, policy):
  method = policy["registry"]["models"][track]
  folder = target(home, part, track)
  root = source(home, part)
  check(len(pins) == 2 and (part != "dev" or list(pins) == TARGETS), "Build pair required")
  driver, original = driver_for(home, part, track, "compiled", pins[0])
  second, replica = driver_for(home, part, track, "repeat", pins[1])
  check(original["outputs"] == replica["outputs"] and original["plan"] == replica["plan"], "Cold native replay differs")
  check(fingerprint(raw.freeze(driver)) == method["engine"] == fingerprint(raw.freeze(second)), "Compiler drift")
  if not folder.exists():
    print(groups.build(driver, root, folder, method["engine"]), flush=True)
  with TemporaryDirectory(dir=home) as tmp:
    repeated = groups.build(second, root, Path(tmp) / "recheck", method["engine"])
  code = repeated["content"]
  groups.trusted(driver, root, folder, code)
  check(
    not repeated["decisions"].get("error") and (part != "dev" or code == DEV[track]),
    "Resolution error or changed development result",
  )
  projection = read(folder / "projection/report.json")
  costs = read(folder / "timing.json")
  summary = read(folder / "batch/release/summary.json") if (folder / "batch").is_dir() else None
  check(
    repeated["files"] == len(driver.plan) and (not summary or not summary["product_releases"]), "Different denominator"
  )
  decision = dict(
    format="texsys.device.study/1",
    part=part,
    track=track,
    assembly=pins,
    content=code,
    outputs=original["outputs"],
    plan=original["plan"],
    policy=file_sha(home / "method.json"),
    source=file_sha(folder / "receipt.json"),
    projections=projection,
    summary=summary,
    timing=costs,
    children=read(folder / "batch/timing.json") if summary else None,
  )
  print(sign(home / ("study-" + part + "-" + track + ".json"), decision), repeated["total_ms"], flush=True)


def recover(home, part, track, ref):
  path = home / ("study-" + part + "-" + track + ".json")
  check(ref and file_sha(path) == ref, "Expected signed study")
  study = read(path)
  check(
    study["policy"] == file_sha(home / "method.json") and study["part"] == part and study["track"] == track,
    "Study drift",
  )
  driver, compiled = driver_for(home, part, track, "compiled", study["assembly"][0])
  check(compiled["outputs"] == study["outputs"] and compiled["plan"] == study["plan"], "Changed native plan")
  folder = target(home, part, track)
  groups.trusted(driver, source(home, part), folder, study["content"])
  check(
    file_sha(folder / "receipt.json") == study["source"]
    and study["projections"] == read(folder / "projection/report.json"),
    "Changed receipt",
  )
  return driver, study, folder


def invoke(home, part, track, ref, policy, act, token):
  evaluator, study, folder = recover(home, part, track, ref)
  if not study["projections"]["tasks"]:
    check(act == "inputs", "No eligible tasks in this study")
    print("Empty task set", flush=True)
    return
  root = home / ("trial-" + part + "-" + track)
  root.mkdir(exist_ok=True)
  details = dict(model=policy["registry"]["models"][track]["model"], baseline=policy["baseline"][track])
  strategy = fixed_wiring if track == "wiring" else fixed_geometry
  version = "29-" + track
  session = trials.Evaluation(
    root, part, folder / "batch/release", evaluator, strategy, details, study["policy"], ref, version
  )
  if act == "inputs":
    session.inputs()
    return
  if act == "execute":
    session.execute(token)
  else:
    session.audit(token)
  groups.trusted(evaluator, source(home, part), folder, study["content"])


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=["freeze", "build", "inputs", "execute", "audit"])
  p.add_argument("--part", choices=cb.STAGES)
  p.add_argument("--track", choices=ds.ENGINES)
  p.add_argument("--policy")
  p.add_argument("--pins", nargs=2)
  p.add_argument("--receipt")
  p.add_argument("--trial")
  a = p.parse_args()
  home = a.home.resolve()
  if a.action == "freeze":
    freeze(home)
    return
  method = registration(home, a.policy)
  check(a.part and a.track, "Supply group and task family")
  if a.action == "build":
    materialize(home, a.part, a.track, a.pins, method)
  else:
    invoke(home, a.part, a.track, a.receipt, method, a.action, a.trial)


if __name__ == "__main__":
  main()
