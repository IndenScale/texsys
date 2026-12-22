"""Register one extension of a frozen material study. Keep the old holdout, new holdout and pressure set separate."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from collections import Counter
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/sections"), str(HERE.parent / "standby")]
import scoped  # noqa:E402
import prior  # noqa:E402
import run_study as previous  # noqa:E402
from run_study import lots, load, seal, write, fingerprint, check, raw  # noqa:E402

ENGINE = "sha256:eccbcfac6d13f7fb5b7e13df993b3ece2407c053c0286efc549465e632d2772d"
DEV = ["stage-3", "sha256:72596ecfe6955e57040f5c3f8eb3ac062bb47eba16f4f055d4927deb69831521"]
LOCK = {
  "pool.json": "sha256:6cd6e0c38a4e2d2f61865164d7d7ef2948ab3899121f4e8058f508592f3bfbf2",
  "downloads.json": "sha256:e0a991ee2254860db11f1af59f113281a28d06fcde955e8d57c89c594e147750",
  "baseline-dev.json": "sha256:57dc1f071e7f0edf2e3fd90f50c1c0deb5cb63313aec6aea5a1d7f4ab963ee52",
  "baseline-reserve.json": "sha256:331f294352e39dc81d1443720f12a70aeb7ceba3a87aa4e273e559fcf89a14f5",
  "attack_before.json": "sha256:38de64ed333f4278fc814c22bc1ab39cd215a6df5db843ba21a56e7e67fd40b6",
  "attack_second.json": "sha256:df94534df13672b4b588637120c0c88829e2a20ebd898f5cdfb9031364f011de",
  "attack_scoped.json": "sha256:59932effb839ad8007131b1aae26d627ca7eb0391e4bc70f314996fff3415165",
}
STANDBY = HERE.parent / "standby"


def registration(home):
  lots.check_pins(home, LOCK)
  folds = {name: prior.labels(home, name, LOCK["downloads.json"])[0] for name in ("dev", "reserve")}
  check(set(folds["dev"]).isdisjoint(folds["reserve"]), "Partition overlap")
  check(
    fingerprint(raw.freeze(scoped)) == ENGINE and fingerprint(raw.freeze(previous.service)) == previous.ENGINE,
    "Engine drift",
  )
  controls = [load(home / p) for p in LOCK if p.startswith("attack")]
  keys = lambda r: {(k, tag): item["inputs"] for k, v in r["results"].items() for tag, item in v.items()}  # noqa:E731
  check(
    all(keys(c) == keys(controls[0]) and c["script"] == seal(HERE / "pressure.py") for c in controls),
    "Different adverse inputs",
  )
  check(controls[-1]["engine"] == ENGINE, "Controls predate engine")
  support = [HERE / p for p in "followup.py screen.py prior.py pressure.py protocol.md method.md".split()]
  support += [STANDBY / p for p in "run_study.py registry.py runner.py challenge.py".split()]
  support += [Path(scoped.__file__).parent / "test_scope.py", HERE.parent / "observation.py"]
  programs = lots.programs(scoped, support)
  _, _, packets = lots.material(scoped, home, "dev", *DEV)
  check(packets, "No admitted reference")
  return dict(
    format="texsys.registry.extend.study/1",
    versions=programs,
    engine=ENGINE,
    development=DEV,
    folds=folds,
    pins=LOCK,
    policy=previous.fit(packets),
    pressure=[c["summary"] for c in controls],
  )


def measured(home, config, fold, release, seen):
  groups = config["folds"][fold]
  info = lots.measured(scoped, home, fold, release, groups, seen)
  before = load(home / ("baseline-" + fold + ".json"))
  check(
    before["program"] == seal(HERE / "prior.py") and before["engine"] == previous.ENGINE, "Missing prior evaluation"
  )
  records = info["records"]
  legacy = before["measures"]["records"]
  changed = {}
  for key, v in records.items():
    left = legacy[key]["work"]
    right = v["work"]
    changed[key] = "stable" if bool(left) == bool(right) else "gained" if right else "lost"
    if left and right:
      check(
        [r["inputs"] for r in left.values()] == [r["inputs"] for r in right.values()], "Different physical inventory"
      )
      check([r["form"] for r in left.values()] == [r["form"] for r in right.values()], "Inconsistent task equivalence")
  info.update(
    transition=dict(Counter(changed.values())),
    change=changed,
    freeze=seal(home / "freeze.json"),
    tier_counts=dict(Counter(str(len(v["inputs"]["tiers"])) for row in records.values() for v in row["work"].values())),
  )
  dest = home / ("measure-" + fold + ".json")
  write(dest, info)
  print(
    seal(dest),
    info["counts"],
    info["transition"],
    info["blockers"],
    info["growth"]["median_ms"],
    len(info["novel"]),
    flush=True,
  )


def run(home, mode, pin, first):
  origin = home / "freeze.json"
  config = registration(home)
  if mode == "register":
    write(origin, config)
    print(seal(origin), config["policy"], flush=True)
    measured(home, config, "dev", DEV, set())
    return
  check(pin == seal(origin) and config == load(origin), "Unsealed study")
  dev = load(home / "measure-dev.json")
  check(dev["freeze"] == pin and dev["origin"] == DEV[1], "Different reference")
  stamp = home / "opened.json"
  if mode == "first":
    check(not stamp.exists() and not (home / "first").exists(), "New run required")
    report = scoped.lots.build(scoped, home / "originals/reserve", home / "first", engine=config["engine"])
    write(stamp, dict(registration=pin, initial=report, development=seal(home / "measure-dev.json")))
    print(seal(stamp), report, flush=True)
    measured(home, config, "reserve", ["first", report["content"]], set(dev["classes"]))
    return
  check(first == seal(stamp), "Wrong observation")
  receipt = load(stamp)
  check(
    receipt["development"] == seal(home / "measure-dev.json") and receipt["registration"] == pin, "Different judgement"
  )
  groups = dict(dev=DEV, reserve=["first", receipt["initial"]["content"]])
  check(
    all(load(home / ("measure-" + label + ".json"))["origin"] == ids[1] for label, ids in groups.items()),
    "Missing results",
  )
  dest = home / "review-01"
  result = lots.campaign(scoped, home, config, dest, STANDBY / "runner.py", groups, previous.alternatives, pin, 17)
  check(
    result["summaries"]["dev"]["metrics"]["constant"]["passed"] == config["policy"]["passed"], "Constant strategy drift"
  )
  check(registration(home) == config, "Inputs changed")
  out = dest / "campaign.json"
  write(
    out,
    dict(
      **result,
      blind=first,
      program=seal(Path(__file__)),
      observations={k: seal(home / ("measure-" + k + ".json")) for k in groups},
    ),
  )
  print(seal(out), result["standalone"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("mode", choices=("register", "first", "review"))
  p.add_argument("--freeze")
  p.add_argument("--first")
  x = p.parse_args()
  run(x.home.resolve(), x.mode, x.freeze, x.first)
