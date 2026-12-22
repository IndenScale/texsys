"""Control pre-registration, cohort execution and independent review of measured-load experiments."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import measurements as experiments  # noqa:E402
from measurements import driver, source_batch, grouped, check, save, read, seal, fingerprint, POWER, RATING, CALIBRATION  # noqa:E402

sys.path[:0] = [str(HERE.parent), str(HERE.parent / "telemetry")]
import paired_quality as paired  # noqa:E402
import ledger  # noqa:E402
import recalibrate  # noqa:E402

sys.path.append(str(HERE.parent / "intake"))
from shipment import pack  # noqa:E402

DEV = "sha256:181c1fa9580fbb5068ed51d75f653a1ee5aa063613cd71b3fe6e234e631c9e32"
GRID = "sha256:338ca5df829a6d218c65e86d7b2c7048c96112d9333c1d876832a609caeb8fb2"


def releases(home, phase, folder, token, kind=driver):
  doc = folder / "study.json"
  check(seal(doc) == token, "Released observations changed")
  result = read(doc)
  check(
    result["method"] == seal(Path(experiments.__file__))
    and result["engine"] == fingerprint(source_batch.freeze(kind))
    and result["split"] == phase
    and result["previous"] == experiments.HISTORY[phase]
    and result["sources"] == experiments.SOURCES,
    "Changed release selection",
  )
  collection = {}
  for code, entry in result["releases"].items():
    if "content" not in entry:
      continue
    src = home / "inputs" / code
    out = folder / code
    grouped.trusted(kind, src, out, entry["content"])
    check(seal(out / "receipt.json") == entry["seal"], "Bound run changed")
    if entry["summary"]["bundles"]:
      collection[phase + "-" + code] = out / "batch/release"
  check(
    sum(len(ledger.packets(v)) for v in collection.values()) == result["summary"]["bundles"],
    "Incomplete representative tasks",
  )
  return collection


def starter(home):
  location = home / "dev-a"
  dev = releases(home, "dev", location, DEV)
  check(len(dev) == 1, "Unexpected calibration inputs")
  p = home / "calibration-b.json"
  check(
    seal(p) == CALIBRATION and read(p)["program"] == seal(Path(recalibrate.__file__)) and read(p)["new"] == GRID,
    "Wrong control calibration",
  )
  source_batch.trusted(recalibrate.grid, home / "grid-b", GRID, home.parent / "telemetry12/originals")
  dev["grid"] = home / "grid-b/batch/release"
  return dev


def version(home):
  base = starter(home)
  files = [
    HERE / p
    for p in (
      "protocol.md",
      "source.py",
      "catalog.py",
      "before.py",
      "measurements.py",
      "power_study.py",
      "recalibrate.py",
      "method.md",
      "separators.py",
    )
  ]
  files.extend([POWER / "test_electric.py", Path(ledger.__file__)])
  check(fingerprint(source_batch.freeze(driver)) == RATING, "Power version drift")
  return dict(
    format="texsys.power.registry/1",
    engine=RATING,
    baseline=experiments.HISTORY,
    sources=experiments.SOURCES,
    dev=DEV,
    series=GRID,
    replay=CALIBRATION,
    controls=paired.settings(driver.proof),
    method={str(p.relative_to(HERE.parents[2])): seal(p) for p in files},
    policies={("grid" if key == "grid" else "session"): ledger.fit(v) for key, v in base.items()},
    cases={k: paired.register(v / "harbor/primary") for k, v in base.items()},
  )


def registration(home, pin):
  path = home / "register-power.json"
  check(pin and seal(path) == pin and read(path) == version(home), "Wrong measurement study")
  return read(path)


def collection(home, phase, folder, stamp, policy):
  if phase == "dev":
    check(stamp == DEV, "Old development reference")
    return starter(home)
  check(read(folder / "study.json")["registration"] == policy, "Wrong trial parent")
  return releases(home, phase, folder, stamp)


def policies(r, prior):
  rules = r["study"]
  o = r["observed"]
  highest = max(v[0] for item in o["waves"] for v in item["phases"])
  p = rules["rating_mw"]
  minimal = 1 + (highest + p - 1) // p
  first = dict(r, observed=dict(o, waves=o["waves"][:1]))
  reduced = driver.proof.solve(first)[1]
  return dict(
    **{key: dict(plan=entry["plan"]) for key, entry in prior["policies"].items()},
    nameplate=dict(plan=[max(3, min(9, minimal)), 0] + [1] * 6),
    peak_optimum=reduced,
    largest=dict(plan=[9, 8] + [1] * 6),
  )


def panel(home, phase, folder, release, pin, root):
  reg = registration(home, pin)
  selection = collection(home, phase, folder, release, pin)
  inputs = {k: paired.register(v / "harbor/primary") for k, v in selection.items()}
  if phase == "dev":
    check(inputs == reg["cases"], "Development tasks changed")
  root.mkdir(parents=True, exist_ok=True)
  index = dict(protocol=pin, split=phase, release=release, cases=inputs)
  save(root / "inputs.json", index)
  return reg, selection, index


def run(home, phase, folder, stamp, pin, root):
  reg, selection, entries = panel(home, phase, folder, stamp, pin, root)
  for k, v in selection.items():
    paired.execute(v / "harbor/primary", root / k, reg["controls"], entries["cases"][k], driver.proof)
  print(seal(root / "inputs.json"), fingerprint(paired.inventory(root)))


def review(home, phase, folder, stamp, pin, root, dest):
  reg, selection, entries = panel(home, phase, folder, stamp, pin, root)
  check(not dest.exists(), "Fresh peer review destination required")
  roster = seal(root / "inputs.json")
  records = {}
  probes = []
  stats = {}
  for key, release in selection.items():
    which = "grid" if key == "grid" else "session"
    rule = reg["policies"][which]
    result, tests = paired.analyze(
      release / "harbor/primary",
      dest,
      root / key,
      reg["controls"],
      entries["cases"][key],
      key,
      ledger.packets(release),
      driver.judge,
      lambda r, rule=rule: policies(r, rule),
      dict(method=pin, inputs=roster, policy=rule),
    )
    records[key] = result
    values = stats[key] = paired.results(result["actions"])
    if phase == "dev":
      for label, spec in rule["policies"].items():
        check(
          values["summary"][label]["thresholds"][str(spec["threshold"])] == spec["count"], "Changed constant baseline"
        )
    probes.extend(tests)
    print(key, len(tests), {k: [v["passed"], v["optimal"]] for k, v in values["summary"].items()}, flush=True)
  repeats = paired.enriched.verify_controls(probes)
  check(reg == registration(home, pin) and roster == seal(root / "inputs.json"), "Changed campaign")
  archive = {}
  dest.mkdir(parents=True, exist_ok=True)
  for source, title in [(dest / "harbor", "texsys-harbor-v20-" + phase), (root, "transfer-20-model-" + phase)]:
    if not source.is_dir():
      continue
    path = dest / (title + ".tar.gz")
    archive[title] = pack(source, path)
    with TemporaryDirectory(dir=dest) as tmp:
      check(pack(source, Path(tmp) / path.name) == archive[title], "Nonreproducible delivery")
  final = {g + "-" + k: v for g, j in records.items() for k, v in j["actions"].items() if g != "grid"}
  outcome = dict(
    format="texsys.metered.quality/1",
    source=stamp,
    protocol=pin,
    observations=roster,
    archives=archive,
    engine=paired.enriched.engine(),
    groups=records,
    results=stats,
    session=paired.results(final) if final else None,
    standalone=repeats,
  )
  code = save(dest / "review.json", outcome)
  paired.enriched.verified(dest / "review.json", code)
  print(code, repeats, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("op", choices=("freeze", "build", "run", "review"))
  p.add_argument("phase", choices=("dev", "first", "second"))
  p.add_argument("--pin")
  p.add_argument("--stamp")
  p.add_argument("--build")
  p.add_argument("--agent")
  p.add_argument("--review")
  args = p.parse_args()
  home = args.work.resolve()
  which = args.phase
  dest = home / (args.build or (which + "-a"))
  results = home / (args.agent or ("model-" + which))
  if args.op == "freeze":
    check(which == "dev", "Freeze from development only")
    print(save(home / "register-power.json", version(home)))
  elif args.op == "build":
    check(which != "dev", "Development already frozen")
    registration(home, args.pin)
    experiments.evaluate(home, which, dest, sign=args.pin)
  elif args.op == "run":
    run(home, which, dest, args.stamp, args.pin, results)
  else:
    review(home, which, dest, args.stamp, args.pin, results, home / (args.review or ("audit-" + which)))
