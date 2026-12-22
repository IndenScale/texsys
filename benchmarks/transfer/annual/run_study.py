"""Compile every enrolled row, seal a common policy, and score paired model runs."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(HERE), str(FACTORY / "annual"), str(HERE.parent)]
import annual_heat as heat  # noqa:E402
from annual_heat import check, fingerprint, file_sha, raw, lib  # noqa:E402
import register  # noqa:E402
import disputes  # noqa:E402
import verified_runs as paired  # noqa:E402
from verified_runs import read, sign  # noqa:E402

PINS = {
  "enrollment": "sha256:927a341c369d42cb519eed084b7ce8dbebab16e92d4d589c78721162a163e7cf",
  "device": "sha256:c84880074878f7b93f8389e792abc0f16acf5e8bbc84b2c649c40ae6480be7b9",
  "properties": "sha256:fc4b08cd5d1c689e68248743d009b423d3ac65594eb318f3d2f9059a01820b23",
  "source": "sha256:a619ac9e74944dff6249c1a3398f2f6382fae093c001914f777cd8a257948042",
}
DEV = "sha256:56ca69ae1b86e5060a5ae9107980ad9f9dda4a6a1f14c71f852c0038b9a42bfc"
STAGES = heat.source.STAGES


def evaluator(home, part):
  return heat.Driver(home, part, PINS)


def basis(home, part):
  return home / "runs" / part


def pilot(home):
  original = home / "trial/dev-b"
  if not original.exists():
    original.parent.mkdir(exist_ok=True)
    raw.build(evaluator(home, "dev"), home / "source", original)
  raw.trusted(evaluator(home, "dev"), original, DEV, home / "source")
  return original / "batch/release"


def freeze(home):
  register.verify(home, PINS["enrollment"])
  release = pilot(home)
  deps = [
    Path(__file__),
    Path(disputes.__file__),
    Path(paired.__file__),
    HERE / "thermo.py",
    HERE / "method.md",
    FACTORY / "annual/test_annual.py",
    FACTORY / "finite/test_choices.py",
    HERE.parent / "intake/shipment.py",
  ]
  return dict(
    format="texsys.annual.policy/1",
    pilot=DEV,
    prior=register.PREVIOUS,
    inputs=PINS,
    tools={str(path.relative_to(lib.ROOT)): file_sha(path) for path in deps},
    engines={p: fingerprint(raw.freeze(evaluator(home, p))) for p in STAGES},
    baseline=paired.common(release),
    model=paired.paired.settings(heat.proof),
  )


def method(home, stamp):
  policy = home / "method.json"
  result = read(policy)
  check(
    stamp and file_sha(policy) == stamp and fingerprint(result) == fingerprint(freeze(home)),
    "Registration or evaluator changed",
  )
  return result


def reopen(home, part, pin):
  dest = basis(home, part)
  driver = evaluator(home, part)
  raw.trusted(driver, dest, pin, home / "source")
  if part == "dev":
    check(pin == DEV, "Pilot results changed")
  release = dest / "batch/release"
  stats = read(release / "summary.json")
  check(
    stats["materials"] == driver.catalog["members"]["counts"][part]["records"]
    and not stats["admission"].get("error")
    and stats["product_releases"] == 0,
    "Stop at compilation errors",
  )
  return driver, release


def materialize(home, part, policy, pin):
  engine = policy["engines"][part]
  dest = basis(home, part)
  dest.parent.mkdir(exist_ok=True)
  if not pin:
    details = raw.build(evaluator(home, part), home / "source", dest, engine)
    print(details, flush=True)
    pin = details["content"]
  driver, release = reopen(home, part, pin)
  print(read(release / "summary.json"), flush=True)
  with TemporaryDirectory(dir=home) as tmp:
    replay = raw.build(driver, home / "source", Path(tmp) / "reproduction", engine)
    check(replay["content"] == pin, "Cold replay disagrees")
  raw.trusted(driver, dest, pin, home / "source")
  record = dict(
    format="texsys.annual.run/1",
    phase=part,
    content=pin,
    engine=engine,
    source=file_sha(dest / "receipt.json"),
    report=file_sha(release / "report.json"),
    stats=read(release / "summary.json"),
    timing=file_sha(dest / "timing.json"),
    batch_timing=file_sha(dest / "batch/timing.json"),
  )
  print(pin, sign(home / ("run-" + part + ".json"), record), replay["total_ms"], flush=True)


def policies(rule, common):
  study = rule["study"]
  o = rule["observed"]
  targets = [o["released_kwh"] * p * 10 for p in study["fractions_pct"]]
  h = study["period_h"]

  def upward(n, d):
    return (n + d - 1) // d

  def heuristic(count):
    actions = [upward(targets[k % 2], count * h * p[3]) if k < 2 * count else 0 for k, p in enumerate(o["point"])]
    peak = max(sum(actions[:2]), sum(actions[2:]))
    equipment = [peak + 1] + [1 + upward(peak * f, c) for f, c in zip(o["rate_lh"], study["skid_lh"], strict=True)]
    return dict(plan=equipment + actions)

  return dict(constant=common, even_energy=heuristic(2), early_only=heuristic(1))


def trial(home, part, policy, stamp, receipt):
  driver, release = reopen(home, part, receipt)
  root = home / ("trial-" + part)
  root.mkdir(exist_ok=True)
  return paired.Evaluation(root, part, release, driver, policies, policy, stamp, receipt, "28")


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("freeze", "build", "repeat", "inputs", "execute", "audit"))
  p.add_argument("--part", choices=STAGES)
  p.add_argument("--policy")
  p.add_argument("--stamp")
  p.add_argument("--trial")
  a = p.parse_args()
  home = a.home.resolve()
  if a.action == "freeze":
    policy = freeze(home)
    print(sign(home / "method.json", policy), policy["baseline"], policy["engines"])
    return
  check(a.part and a.policy, "Specify signed policy and group")
  policy = method(home, a.policy)
  if a.action in {"build", "repeat"}:
    check((a.action == "repeat") == bool(a.stamp), "Specify a receipt for replay only")
    materialize(home, a.part, policy, a.stamp)
    return
  session = trial(home, a.part, policy, a.policy, a.stamp)
  if a.action == "inputs":
    session.inputs()
    return
  check(a.trial, "Expected trial seal")
  if a.action == "execute":
    session.execute(a.trial)
  else:
    session.audit(a.trial)
  reopen(home, a.part, a.stamp)


if __name__ == "__main__":
  main()
