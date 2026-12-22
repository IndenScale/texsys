"""Freeze the two development releases, then measure all decision classes without retuning."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from math import ceil
from fractions import Fraction as F

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "plant")]
import study_inputs as compiler  # noqa:E402
from study_inputs import check, file_sha, seal, read, STUDIES, PHASES  # noqa:E402
import trial_set as transport  # noqa:E402
import reserve_trials as old  # noqa:E402
import answer_capture as custody  # noqa:E402

DEV = {
  "dualfeed": "sha256:05169ac917d6dfd4674be4c8e3a408fd127c5182d4fe293ab7acd8d7e781ce4d",
  "central": "sha256:31ca4b9abaa5d950dabb5d3fba3c1807cd76749211788dc88e8a7b898c7f5829",
}
REVIEW = {
  "dualfeed": "sha256:b3be6c44eb7ccdf3e11f5776d03d84ba799a261260c02089736472ecbed877fb",
  "central": "sha256:c14334326bcd49109d0fe40ed23d0198085a0465253ed1ed709d517bbaf5e41e",
}


def sizing(rule, common):
  f = rule["observed"]
  t = rule["study"]
  opts = t["options"]
  small = f["kind"] == "equipment"
  upper = t["maximum_per_zone"]
  load = f["stress_w"]

  def uniform(limit, physical):
    ranked = []
    for i, (va, w, weight) in enumerate(opts, 1):
      useful = min(F(va * 95, 100), w) if physical else w
      slots = min(8, useful // load) if small else useful
      target = 30 if small else load
      if slots:
        count = ceil(F(target) / (slots * limit))
        if 1 <= count <= upper:
          ranked.append((count * weight, i, count))
    _, key, n = min(ranked, default=(0, len(opts), upper))
    return dict(plan=[key, n] * 3)

  return dict(
    constant=common,
    equal=uniform(2, True),
    healthy=uniform(3, True),
    rated=uniform(2, False),
    maximum=dict(plan=[len(opts), upper] * 3),
  )


def programs():
  app = compiler.capture.APP
  return transport.programs(
    [
      Path(__file__),
      Path(compiler.__file__),
      Path(custody.__file__),
      Path(old.__file__),
      compiler.REGISTRY,
      *(HERE / n for n in ("transfer.md", "network_check.py", "recheck_heat.py", "marginal.py", "blind.py")),
      HERE.parent / "plant/dispatch_reference.py",
      HERE.parent / "capped_submissions.py",
      HERE.parent / "replay_rejections.py",
      app.parent / "scoped/open_loop.py",
      app.parent / "scoped/reintroduction.py",
      *(app / n for n in ("test_power_studies.py", "test_published_fields.py", "routing.toml", "route_claims.py")),
    ]
  )


def freeze(w):
  plans = {}
  for name, pin in DEV.items():
    g, stamp = compiler.sources(w, "dev", name, pin)
    ref = w / "release" / name / "dev-review.json"
    check(file_sha(ref) == REVIEW[name], "Changed calibration")
    d = read(ref)
    check(d.get("pin", d.get("release")) == pin, "Wrong reference source")
    if name == "central":
      check(
        all(
          x["admitted_only"]["n"] == 0
          for data in d["classes"].values()
          for mode in data["comparisons"].values()
          for x in mode.values()
        ),
        "Unresolved reference disagreement",
      )
    plans[name] = dict(development=pin, review=REVIEW[name], **transport.calibration(g, stamp))
  return dict(
    format="texsys.duty.measurement/1",
    initial=compiler.capture.PIN,
    dev=compiler.DEV,
    sensor=compiler.SENSOR,
    routing=compiler.routing.path_pin(),
    programs=programs(),
    studies=plans,
  )


def control(w, pin):
  f = w / "method.json"
  check(pin and file_sha(f) == pin, "Missing original method")
  c = read(f)
  check(
    c["initial"] == compiler.capture.PIN
    and c["dev"] == compiler.DEV
    and c["sensor"] == compiler.SENSOR
    and c["programs"] == programs()
    and c["routing"] == compiler.routing.path_pin(),
    "Changed protocol",
  )
  for name in STUDIES:
    plan = c["studies"][name]
    path = w / "release" / name
    check(
      file_sha(path / "dev.json") == plan["development"] == DEV[name]
      and file_sha(path / "dev-review.json") == plan["review"] == REVIEW[name]
      and plan["engine"] == compiler.routing.traced.policy(compiler.routing.traced.Driver(STUDIES[name], [])),
      "Changed decision basis",
    )
  return c


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("freeze", "issue", "package", "inputs", "execute", "audit"))
  p.add_argument("--policy")
  p.add_argument("--study", choices=STUDIES)
  p.add_argument("--phase", choices=PHASES)
  p.add_argument("--observed")
  p.add_argument("--release")
  p.add_argument("--trial")
  a = p.parse_args()
  w = a.home.resolve()
  if a.action == "freeze":
    print(seal(w / "method.json", freeze(w)), flush=True)
    return
  stage = a.phase
  name = a.study
  plan = control(w, a.policy)["studies"][name]
  root = w / "release" / name
  if a.action == "issue":
    check(
      stage in PHASES[1:] and (stage == "first" or all((w / "release" / n / "first.json").exists() for n in STUDIES)),
      "Premature phase",
    )
    compiler.issue(w, stage, name, a.observed, plan["engine"], a.policy)
    return
  g, stamp = compiler.sources(w, stage, name, a.release, a.policy, plan["engine"])
  if not stamp["summary"]["classes"]:
    print("no authorized cases", stage, name)
    return
  if a.action == "package":
    transport.archive(g.restored(stamp), g, stamp, "v34-" + name + "-library-" + stage, root)
    return
  fn = sizing if name == "dualfeed" else old.fixed
  session = transport.session(g, stamp, plan, a.policy, root, stage, fn, "34-" + name)
  if a.action == "inputs":
    session.inputs()
  elif a.action == "execute":
    custody.retain(session, a.trial)
  else:
    custody.manifest(session, a.trial)
    session.audit(a.trial)


if __name__ == "__main__":
  main()
