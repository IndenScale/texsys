"""Rebuild the sampling statement and freeze both independent and multiple-duty selectors before the first unseen run."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from series_report import MODEL, view, fit, source_batch, rig, joint, load, check, seal, write, ONE, MULTI  # noqa: E402
from travel_paths import lib  # noqa: E402
from accumulate import ENGINE, COMMON  # noqa: E402
from grouping import group, ACQUIRED  # noqa: E402
import before_force as old  # noqa: E402
from enriched import engine  # noqa: E402

GATED = {
  "dev": "sha256:42d43e26d7594a63e550111f80ff726f302cc4941f9aab77d1dec5f1a5cc6078",
  "reserve": "sha256:84ddf9c1b04d9cea15cb5580cb43d5cc1973f0e70b97fd459c2d618ce1756abf",
}
SETS = {
  "dev": "sha256:35fad62f0e3949c13c8a4003af375d86ffffd09cd8dd736faa38222685b9c73b",
  "reserve": "sha256:9abd669e82d24f1ff7a3ba3ecc2158c9864a879d44818a9695d9e731b42f56e2",
}
GROUPS = dict(single=["dev-a", ONE], joint=["joint-a", MULTI])
BASELINE = {
  "full-dev.json": "sha256:357b98a364185062dd208840f6b342c9fade7f2dc51a1dd678005043a933fef9",
  "lineage-dev.json": "sha256:ddcaae837f5fc958352525ec939cc9afe7ad94135e2ee25a7a916f992703fffe",
  "repeat-origin.json": "sha256:12389ee4176823330bc56b7f44379ac134306734a2f485842db79c75130585fe",
}
EXPECT = dict(single=ENGINE, joint=COMMON)


def pinned():
  paths = [
    HERE / f
    for f in "protocol.md registry.py before_force.py grouping.py native_force.py origin_trial.py replay_origin.py series_report.py accumulate.py method.md freeze_force.py runner.py".split()
  ]
  paths += [
    HERE.parent / f
    for f in (
      "recordings/growth.py",
      "paired_actions.py",
      "scored_runs.py",
      "program.py",
      "compute/Containerfile",
      "intake/shipment.py",
    )
  ]
  paths += [HERE.parent.parent / "engineering/evaluate_model.py", rig.HOME / "test_travel.py"]
  return {str(p.relative_to(lib.ROOT)): seal(p) for p in paths}


def original(home, fold):
  prior = home / ("earlier-" + fold + ".json")
  source = home / ("sets-" + fold + ".json")
  check(seal(prior) == GATED[fold] and seal(source) == SETS[fold], "Measurement population changed")
  build = load(prior)
  earlier = home / ("earlier-" + fold)
  check(
    build["engine"] == old.OLD
    and build["registry"] == old.POOL
    and build["acquisition"] == ACQUIRED
    and seal(earlier / "receipt.json") == build["receipt"]
    and build["program"] == seal(Path(old.__file__)),
    "Earlier results changed",
  )
  source_batch.trusted(old.bank, earlier, build["content"], home / "originals" / fold)
  _, members = group(home, fold)
  check(
    load(source)["members"] == members
    and load(source)["source"] == ACQUIRED
    and load(source)["program"] == seal(HERE / "grouping.py"),
    "Changed grouping",
  )
  return dict(
    grouping=SETS[fold],
    previous=GATED[fold],
    previous_identity=build["content"],
    documents=len(members),
    series=len({k.split("/")[0] for k in members}),
  )


def qualification(home):
  selection = {w: original(home, w) for w in ("dev", "reserve")}
  for f, pin in BASELINE.items():
    check(seal(home / f) == pin, "Changed validation")
  check(
    load(home / "lineage-dev.json")["settings"] == GROUPS
    and load(home / "full-dev.json")["program"] == seal(HERE / "native_force.py")
    and load(home / "repeat-origin.json")["program"] == seal(HERE / "replay_origin.py"),
    "Development evidence changed",
  )
  controls = {}
  for kind, (name, content) in GROUPS.items():
    _, report, root = view(home, "dev", kind, name, content)
    check(load(home / name / "receipt.json")["body"]["engine"] == EXPECT[kind], "Inconsistent engine")
    controls[kind] = fit(root)
    check(controls[kind]["tasks"] == report["classes"], "Uncalibrated decision")
  return dict(
    format="texsys.force.freeze/1",
    selection=selection,
    development=GROUPS,
    programs=pinned(),
    runner=engine(),
    receipts=BASELINE,
    expect=EXPECT,
    policies=controls,
    model=MODEL,
    registry=old.POOL,
    capture=ACQUIRED,
  )


def confirm(home, pin):
  file = home / "freeze.json"
  check(seal(file) == pin and load(file) == qualification(home), "Registration changed")
  return load(file)


def run(home, pin, first):
  target = home / "freeze.json"
  if not pin:
    check(
      not first and not any((home / f).exists() for f in ("freeze.json", "first", "joint-first", "blind.json")),
      "Existing study",
    )
    doc = qualification(home)
    write(target, doc)
    print(seal(target), doc["selection"], flush=True)
    return
  doc = confirm(home, pin)
  if not first:
    print(seal(target))
    return
  receipt = home / "blind.json"
  check(not receipt.exists(), "Existing first release")
  runs = {}
  for kind, name in (("single", "first"), ("joint", "joint-first")):
    src = home / "originals/reserve" if kind == "single" else home / "sets/reserve"
    if kind == "single":
      info = source_batch.build(rig, src, home / name, EXPECT[kind])
    else:
      info = joint.lots.build(joint, src, home / name, EXPECT[kind])
    check(not info["decisions"].get("error"), "Input error. Keep original run")
    view(home, "reserve", kind, name, info["content"])
    runs[kind] = [name, info["content"]]
    print(kind, info, flush=True)
  check(doc == confirm(home, pin), "Protocol drift")
  write(receipt, dict(format="texsys.force.first/1", policy=pin, runs=runs))
  print(seal(receipt), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--expect")
  p.add_argument("--first", action="store_true")
  a = p.parse_args()
  run(a.home.resolve(), a.expect, a.first)
