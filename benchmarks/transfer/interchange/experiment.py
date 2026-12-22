"""Seal product families before opening the next batch. All flavors use the same input and release drivers."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(HERE), str(BASE / "interchange")]
import register as roster  # noqa:E402
import catalog_release as factory  # noqa:E402
from catalog_release import study, check, read, fingerprint, file_sha  # noqa:E402

sys.path.insert(0, str(HERE.parent))
import verified_runs as paired  # noqa:E402

PIN = {
  "index.json": "sha256:b040d34f2d4c67b9813361825856491b257c50a1f52806d0a00e4bf09ba4a642",
  "before.json": "sha256:dc6603dc6c2fad5a4493ce38f4d4f7d1443062e1b03bc514303aafb7d693acd7",
  "fixtures-pilot.json": "sha256:1371ec6e3428574eedf95f5206e28b079bed175a8342b11b44aeb1471be38dc5",
  "tests-pilot/receipt.json": "sha256:6b3f04f119173902d0508f02d09099342e64ad19b545d450836fe61658a4751f",
  "run-dev/receipt.json": "sha256:f9880433bb4bf764713819e18d002e6fe1afdac9e44e1d517fcfe805e93eaeb8",
}
STAGES = roster.STAGES
ENGINE = "sha256:b20af85405984d596a288cd7a9bd308c99018f29ec22695b88007a9ad2d1b039"
KINDS = ("racksteps", "directbanks")


def sources(home, phase):
  check(phase in STAGES, "Unknown phase")
  return sorted((home / "originals").glob(phase + "-*"))


def fixed(rule, common):
  if rule["field"] == "aidc":
    even = [5] * 6
    dense = [7, 7, 1] * 2
  else:
    side = (rule["observed"]["large"] + 1) // 2
    even = [0, (side + 15) // 16, 0] * 2
    dense = [0, 0, (side + 23) // 24] * 2
  return dict(constant=common, even={"plan": even}, dense={"plan": dense})


def fixtures(home):
  return home / "fixtures-pilot.json", PIN["fixtures-pilot.json"]


def pin_policy(home):
  check(all(file_sha(home / name) == key for name, key in PIN.items()), "Missing source or development seal")
  before = read(home / "before.json")
  check(
    before["index"] == PIN["index.json"]
    and before["code"] == file_sha(HERE / "incumbent.py")
    and all(file_sha(home / "previous" / (p + ".json")) == seal for p, seal in before["phases"].items()),
    "Baseline changed",
  )
  check(fingerprint(factory.current()) == ENGINE, "Changed engine")
  programs = [
    Path(__file__),
    HERE / "method.md",
    HERE / "register.py",
    HERE / "incumbent.py",
    HERE / "recheck.py",
    HERE / "single_insert.py",
    BASE / "interchange/test_interchange.py",
    Path(paired.__file__),
    HERE.parent / "intake/shipment.py",
  ]
  return {str(p.relative_to(study.lib.ROOT)): file_sha(p) for p in programs}


def frozen(home):
  programs = pin_policy(home)
  roster.verify(home, PIN["index.json"])
  roots = sources(home, "dev")
  for dest in ("tests-pilot", "run-dev"):
    factory.trusted(home / dest, PIN[dest + "/receipt.json"], roots)
  a, b = [read(home / k / "receipt.json")["inventory"]["semantic"] for k in ("tests-pilot", "run-dev")]
  check(a == b, "Development replay drift")
  data, _ = factory.scan(roots)
  check(factory.reference(data) == read(fixtures(home)[0]), "Untraceable reference components")
  base = home / "run-dev/run/products"
  common = {k: paired.common(base / k / "release") for k in KINDS}
  return dict(
    format="texsys.interchange.experiment/1",
    source=PIN,
    programs=programs,
    engine=ENGINE,
    development=a,
    model=paired.paired.settings(study.proof),
    controls=common,
  )


def confirmed(home, pin):
  path = home / "method.json"
  check(pin and file_sha(path) == pin, "Unsigned plan")
  policy = read(path)
  check(
    policy["source"] == PIN and policy["engine"] == ENGINE and policy["programs"] == pin_policy(home),
    "Acquisition or study changed",
  )
  return policy


def compile_phase(home, phase):
  check(phase in STAGES[1:], "Only access new batches after registration")
  roster.verify(home, PIN["index.json"], [phase])
  if phase == "second":
    check((home / "group-first.json").is_file(), "First observation must be complete")
  roots = sources(home, phase)
  for prefix in ("run-", "repeat-"):
    out = home / (prefix + phase)
    if out.exists():
      stamp = read(home / (prefix + phase + ".json"))
      factory.trusted(out, stamp["pin"], roots)
    else:
      stamp = factory.build(roots, out, fixtures(home), expected=ENGINE)
      paired.sign(home / (prefix + phase + ".json"), stamp)
    print(prefix + phase, stamp["pin"], round(stamp["seconds"], 3), stamp["semantic"], flush=True)


def checked(home, phase, pin):
  dest = home / ("run-" + phase)
  run = factory.trusted(dest, pin, sources(home, phase))
  check(read(run / "summary.json")["anchors"] == fixtures(home)[1], "Component substitution")
  return run


def inventory(home, phase, policy):
  pins = {}
  for prefix in ["run-dev", "tests-pilot"] if phase == "dev" else ["run-" + phase, "repeat-" + phase]:
    pin = PIN.get(prefix + "/receipt.json") if phase == "dev" else read(home / (prefix + ".json"))["pin"]
    run = factory.trusted(home / prefix, pin, sources(home, phase))
    pins[prefix] = dict(
      pin=pin, inventory=read(run.parent / "receipt.json")["inventory"], clock=read(run / "clock.json")
    )
  check(len({p["inventory"]["semantic"] for p in pins.values()}) == 1, "Cold builds differ")
  run = home / ("run-" + phase) / "run"
  raw = read(run / "raw.json")
  links = read(run / "links.json")
  cases = read(run / "readings.json")
  decisions = read(run / "decisions.json")
  old = read(home / "previous" / (phase + ".json"))
  check(old["index"] == PIN["index.json"], "Detached old cohort")
  group = {k: r for k, r in roster.verify(home, PIN["index.json"], [phase])["entries"].items() if r["phase"] == phase}
  origin = {}
  for k, item in links.items():
    parts = Path(item["path"]).parts
    check(len(parts) == 3 and parts[1] in group, "Unregistered original")
    if not parts[2].startswith("f000."):
      continue
    unit = parts[1]
    check(
      unit not in origin and item["source"] == group[unit]["files"][parts[2]]["sha"] == raw[k]["source"],
      "Projection not 1:1 with original",
    )
    origin[unit] = k
  check(group.keys() == origin.keys() == old["records"].keys(), "Denominator mismatch")
  subjects = {}
  for unit, k in origin.items():
    r = cases[k]
    before = old["records"][unit]
    subjects[unit] = dict(
      method=r.get("schema"),
      entity=r.get("entity"),
      kind=group[unit]["source"]["kind"],
      old=before["admission"],
      old_tasks=len(before["tasks"]),
      read=r["read"],
      projected=r["status"] == "pass",
      issues=r["issues"],
      peers=r["peer_count"],
      facts=r["facts"],
      decision=decisions[k],
    )
  headline = read(run / "summary.json")
  check(not any(d["admission"].get("error") for d in headline["stages"].values()), "Retain solver errors for diagnosis")
  results = dict(
    phase=phase,
    policy=policy,
    replays=pins,
    summary=headline,
    prior=old["summary"],
    index=PIN["index.json"],
    members=subjects,
  )
  dest = home / ("group-" + phase + ".json")
  seal = roster.compact(dest, results)
  print(
    phase, len(subjects), seal, {k: (v["records"], v["classes"]) for k, v in headline["batches"].items()}, flush=True
  )
  return results


def trial(home, phase, name, policy, stamp):
  root = home / ("trial-" + phase + "-" + name)
  root.mkdir(exist_ok=True)
  release = checked(home, phase, stamp) / "products" / name / "release"
  method = dict(policy, baseline=policy["controls"][name])
  return paired.Evaluation(
    root, phase, release, factory.modules()[name], fixed, method, file_sha(home / "method.json"), stamp, "31-" + name
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=["freeze", "build", "inputs", "execute", "audit"])
  p.add_argument("--part", choices=STAGES)
  p.add_argument("--study", choices=KINDS)
  p.add_argument("--policy")
  p.add_argument("--group")
  p.add_argument("--trial")
  a = p.parse_args()
  home = a.home.resolve()
  if a.action == "freeze":
    policy = frozen(home)
    print(paired.sign(home / "method.json", policy), policy["controls"])
  else:
    policy = confirmed(home, a.policy)
    check(a.part, "Specify phase")
    if a.action == "build":
      if a.part != "dev":
        compile_phase(home, a.part)
      inventory(home, a.part, a.policy)
    else:
      src = home / ("group-" + a.part + ".json")
      check(a.group and file_sha(src) == a.group and a.study, "Expected external group seal")
      group = read(src)
      check(group["policy"] == a.policy and group["phase"] == a.part, "Wrong phase")
      stamp = group["replays"]["run-" + a.part]["pin"]
      session = trial(home, a.part, a.study, policy, stamp)
      if a.action == "inputs":
        session.inputs()
      elif a.action == "execute":
        session.execute(a.trial)
      else:
        session.audit(a.trial)
      checked(home, a.part, stamp)
