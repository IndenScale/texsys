"""Pre-register transfer policies from the development panel, then open exactly one sealed holdout."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction
from itertools import permutations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "tools/environment_factory/standby"), str(HERE.parent), str(HERE)]
import service  # noqa: E402
import lot_study as lots  # noqa: E402
from lot_study import check, load, write, seal, fingerprint  # noqa: E402
from service import raw, proof  # noqa:E402

DEV = ["dev-04", "sha256:fb6b2ea9a8a47e6ad31a86412ab1c681b04334adeda4c6cb63c23112c0604be2"]
ENGINE = "sha256:e15636a9a7d7d61045b356973087cd1093b3317ae4fc39fced112b9a56f1ecce"
LOCK = {
  "pool.json": "sha256:86b59bc2e7ce5b4518c9527f25b8afd7b22e649b712a3e629b910b8bbc351f38",
  "downloads.json": "sha256:bec7f5ef50ba7ce95fb76204a7f4eb4855396209460fe50ce67f29b7441d418d",
  "baseline-dev.json": "sha256:05554c45192c28502e2bc50fdf58cc3b8d6c4c37965d96e1f4148cdcf42ab6c5",
  "baseline-reserve.json": "sha256:90bef670930ce00c33b009ab49cbe81bf5a3fa6d8a7df947b3f0974f4605584e",
  "attack_baseline.json": "sha256:1fe3fea02433389247e75111515f3dbadaf1b1fc7c38f7fcc96ec70a7b97952d",
  "attack_second.json": "sha256:2f4e57a086693bad90d4df864ba9773d0800ac485c5976af3aa2e0638a31c026",
  "attack_adjust.json": "sha256:06a1a4d79f4198d0402f52bc5bbc360d29891b76d9189ff8796ca6da94cd250d",
  "attack_revision.json": "sha256:01f75116b0840e4fea2f0b8027784744f02762443d0b8c4f306e66fc58310a6d",
}


def cycle(rule, seq, restart=False):
  answer = []
  start = 0
  for n, _ in rule["observed"]["tiers"]:
    row = [0] * 6
    for j in range(n):
      row[seq[(j + start) % len(seq)]] += 1
    answer.append(row)
    if not restart:
      start += n
  return dict(plan=answer)


def alternatives(rule, policy):
  return dict(
    constant=cycle(rule, policy["order"]),
    fixed_order=cycle(rule, [0, 3, 4, 1, 2, 5]),
    restart=cycle(rule, policy["order"], True),
    primary_only=cycle(rule, [0, 3, 4]),
  )


def fit(packets):
  def rank(seq):
    prices = []
    for item in packets.values():
      rule = item["profile"]["recipe"]
      price = proof.calculate(rule, cycle(rule, seq))
      if price:
        prices.append(Fraction(item["certificate"]["proof"]["value"], price))
    return -len(prices), -prices.count(1), -sum(prices), seq

  n, k, p, mode = min(map(rank, permutations(range(6))))
  return dict(tested=720, order=list(mode), passed=-n, optimal=-k, efficiency=float(-p / len(packets)))


def registration(home):
  lots.check_pins(home, LOCK)
  check(fingerprint(raw.freeze(service)) == ENGINE, "Changed service model")
  names = "registry.py before.py challenge.py run_study.py runner.py protocol.md method.md".split()
  programs = lots.programs(service, [HERE / n for n in names])
  analysis = [load(home / n) for n in LOCK if n.startswith("attack")]
  baseline = {k: v["inputs"] for k, v in analysis[0]["results"].items()}
  check(all({k: v["inputs"] for k, v in r["results"].items()} == baseline for r in analysis), "Pressure sample changed")
  check(
    analysis[-1]["engine"] == ENGINE and analysis[-1]["program"] == seal(HERE / "challenge.py"),
    "Missing same-engine adverse checks",
  )
  sample = load(home / "pool.json")
  check(sample["script"] == seal(HERE / "registry.py"), "Changed selection")
  folds = {
    fold: {r["id"]: r["registry"] for r in sample["rows"] if r["partition"] == fold} for fold in ("dev", "reserve")
  }
  _, _, packets = lots.material(service, home, "dev", *DEV)
  return dict(
    format="texsys.registry.study/1",
    versions=programs,
    pins=LOCK,
    development=DEV,
    folds=folds,
    engine=ENGINE,
    policy=fit(packets),
    historical_attacks=[r["counts"] for r in analysis],
  )


def view(home, pin):
  path = home / "freeze.json"
  check(pin == seal(path) and load(path) == registration(home), "Different or unsealed study")
  return load(path)


def replay(home, config, group, entry, seen):
  report = lots.measured(service, home, group, entry, config["folds"][group], seen)
  report["trial"] = seal(Path(__file__))
  report["freeze"] = seal(home / "freeze.json")
  report["backup_power_inferred"] = False
  report["fleet_types"] = dict(
    Counter(str(len(r["inputs"]["tiers"])) for row in report["records"].values() for r in row["work"].values())
  )
  output = home / ("measure-" + group + ".json")
  write(output, report)
  print(
    group,
    seal(output),
    report["groups"],
    report["blockers"],
    report["growth"]["median_ms"],
    len(report["novel"]),
    flush=True,
  )
  return report


def run(home, mode, freeze, answer):
  if mode == "register":
    x = registration(home)
    dest = home / "freeze.json"
    write(dest, x)
    print(seal(dest), x["policy"])
    replay(home, x, "dev", DEV, set())
    return
  config = view(home, freeze)
  start = load(home / "measure-dev.json")
  check(start["origin"] == DEV[1] and start["freeze"] == freeze, "Different development")
  if mode == "first":
    check(not (home / "first").exists() and not (home / "opened.json").exists(), "Do not replace the first result")
    response = service.lots.build(service, home / "originals/reserve", home / "first", engine=config["engine"])
    target = home / "opened.json"
    write(target, dict(registration=freeze, initial=response, development=seal(home / "measure-dev.json")))
    print(seal(target), response, flush=True)
    replay(home, config, "reserve", ["first", response["content"]], set(start["classes"]))
    return
  check(answer and seal(home / "opened.json") == answer, "Changed first run")
  initial = load(home / "opened.json")
  check(
    initial["registration"] == freeze and initial["development"] == seal(home / "measure-dev.json"), "Changed reference"
  )
  groups = dict(dev=DEV, reserve=["first", initial["initial"]["content"]])
  dest = home / "review-01"
  report = lots.campaign(service, home, config, dest, HERE / "runner.py", groups, alternatives, freeze, 16)
  check(report["summaries"]["dev"]["metrics"]["constant"]["passed"] == config["policy"]["passed"], "Preset drift")
  check(view(home, freeze) == config, "Protocol changed")
  path = dest / "campaign.json"
  write(
    path,
    dict(
      **report,
      blind=answer,
      program=seal(Path(__file__)),
      observations={k: seal(home / ("measure-" + k + ".json")) for k in groups},
    ),
  )
  print(seal(path), report["standalone"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("mode", choices=("register", "first", "review"))
  p.add_argument("--freeze")
  p.add_argument("--answer")
  a = p.parse_args()
  run(a.home.resolve(), a.mode, a.freeze, a.answer)
