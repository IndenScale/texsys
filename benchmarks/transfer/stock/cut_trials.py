"""Registered agent comparison with a maximum-coverage input-blind submission on earlier classes."""

from __future__ import annotations
from argparse import ArgumentParser
from fractions import Fraction
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cut_inputs as creator  # noqa:E402
from cut_inputs import study, signed, check, seal, PHASES  # noqa:E402
import trial_set as transport  # noqa:E402
import answer_capture as custody  # noqa:E402

POLICY = "sha256:97e58f8600e20fb35e1b7129b59e63b55ab76033a5df8f67e8111c809ce2bbec"
SOURCES = dict(
  archived="sha256:cb36baf10004bf1e34ff0c14968bb1ecf2ed5048b803ff0abeaf9da3247ea637",
  dev="sha256:b0f4fa74818c4df67d36b61cdf8de95bae72a3163937f52539001a5f63c63396",
)
SAMPLE = 32
VERSION = "35-clearcut"


def training(w):
  records = {}
  for phase, pin in SOURCES.items():
    card = signed(w / "cuts/release" / (phase + ".json"), pin)
    check(card["policy"] == POLICY and card["phase"] == phase, "Different prior")
    obs = signed(w / "cuts" / (phase + ".json"), creator.KNOWN[phase])["records"]
    for k, v in card["group"]["entries"].items():
      if v.get("task"):
        records.setdefault(v["form"], (obs[k]["facts"], v["metrics"]["value"]))
  return records


def blind(records):
  # At fixed orientation, shift and sheet orientation, maximal dimensions admit a superset of any smaller sheet.
  # Reduce to the componentwise maximum of the supported minima for the cheapest sheet with that coverage.
  best = None
  total = 0
  for q in range(4):
    for width, height in ((580, 420), (420, 580)):
      tally = np.zeros((study.SPAN, study.SPAN), np.int32)
      x = tally.copy()
      y = tally.copy()
      benefit = np.zeros_like(tally, dtype=np.int64)
      for f, value in records.values():
        m, n = f["frame"]
        i, j = f["inset_um"]
        a, b, s, t = (n, m, j, i) if q % 2 else (m, n, i, j)
        w = study.minimum(m, i, a, s)[None, :]
        h = study.minimum(n, j, b, t)[:, None]
        use = (w <= width) & (h <= height) & ~study.exclusion(f["forbidden"][q])
        tally += use
        benefit += use * value
        np.maximum(x, w, out=x, where=use)
        np.maximum(y, h, out=y, where=use)
      maximum = int(tally.max())
      if maximum == 0 or maximum < total:
        continue
      for cy, cx in np.argwhere(tally == maximum):
        cy, cx = int(cy), int(cx)
        w, h = int(x[cy, cx]), int(y[cy, cx])
        score = Fraction(int(benefit[cy, cx]), w * h)
        item = (-maximum, -score, [q, cx - study.LIMIT, cy - study.LIMIT, w, h])
        if best is None or item < best:
          best = item
          total = maximum
  check(best is not None, "No eligible designs")
  plan = dict(plan=best[2])
  values = []
  for f, value in records.values():
    rule = study.recipe(f)
    cost = study.proof.calculate(rule, plan)
    _, public = study.kernel.assess(rule, plan["plan"])
    check(cost == (public["value"] if public else None), "Blind decision mismatch")
    if cost is not None:
      values.append(Fraction(value, cost))
  check(total == len(values) and -best[1] == sum(values), "Unreproducible blind score")
  score = -best[1] / len(records)
  return dict(
    choice=plan,
    support=total,
    optimal=values.count(1),
    mean_efficiency=[score.numerator, score.denominator],
    classes=len(records),
  )


def width(m, i):
  return max(50, (5000 * m + 14100 - 2 * i + 999) // 1000)


def fixed(rule, common, constant):
  f = rule["observed"]
  m, n = f["frame"]
  i, j = f["inset_um"]
  horizontal = [0, m, 0, width(m * 2, i), width(n, j)]
  vertical = [0, 0, n, width(m, i), width(n * 2, j)]
  choice = min((horizontal, vertical), key=lambda p: (min(p[3:]) > 420 or max(p[3:]) > 580, p[3] * p[4], p))
  return dict(
    constant=common,
    prior_blind=dict(plan=[0, -12, -47, 580, 420]),
    fitted_blind=constant,
    parallel=dict(plan=vertical),
    envelope=dict(plan=choice),
  )


def programs():
  return transport.programs(
    [
      Path(__file__),
      Path(creator.__file__),
      Path(custody.__file__),
      HERE / "trial.md",
      HERE / "test_cut_trials.py",
      HERE / "clearance.md",
    ]
  )


def protocol(w):
  g, dev = creator.reopen(w, "dev", SOURCES["dev"], POLICY)
  return dict(
    format="texsys.clearance.trials/1",
    known=SOURCES,
    programs=programs(),
    issuer=POLICY,
    sample=SAMPLE,
    blind=blind(training(w)),
    **transport.calibration(g, dev["group"]),
  )


def control(w, pin):
  plan = signed(w / "cuts/protocol.json", pin)
  check(
    plan["known"] == SOURCES
    and plan["issuer"] == POLICY
    and plan["programs"] == programs()
    and plan["sample"] == SAMPLE,
    "Unregistered protocol",
  )
  return plan


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("freeze", "package", "inputs", "execute", "audit"))
  p.add_argument("--phase", choices=PHASES)
  p.add_argument("--policy")
  p.add_argument("--release")
  p.add_argument("--trial")
  args = p.parse_args()
  home = args.home.resolve()
  root = home / "cuts"
  phase = args.phase
  if args.action == "freeze":
    plan = protocol(home)
    print(seal(root / "protocol.json", plan), plan["blind"], flush=True)
    return
  plan = control(home, args.policy)
  check(args.release and (phase not in SOURCES or args.release == SOURCES[phase]), "Missing release")
  g, card = creator.reopen(home, phase, args.release, POLICY)
  stamp = card["group"]
  check(stamp["summary"]["classes"], "Empty collection")
  if args.action == "package":
    transport.archive(transport.load_set(g, stamp, plan), g, stamp, "v35-clearcut-library-" + phase, root)
    return
  check(phase != "archived", "Historical agents are replayed only")
  sample = SAMPLE if phase == "dev" else None

  def baselines(rule, common):
    return fixed(rule, common, plan["blind"]["choice"])

  session = transport.session(g, stamp, plan, args.policy, root, phase, baselines, VERSION, sample)
  if args.action == "inputs":
    session.inputs()
  elif args.action == "execute":
    custody.retain(session, args.trial)
  elif args.action == "audit":
    custody.manifest(session, args.trial)
    session.audit(args.trial)


if __name__ == "__main__":
  main()
