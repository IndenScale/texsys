"""Recompile every predeclared target using West DTS dependencies. Never modify an original receipt."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys
import subprocess
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_assembly as original  # noqa:E402
from run_assembly import ds, raw, groups, cb, check, fingerprint, file_sha, sign, read  # noqa:E402
import west_scope as west  # noqa:E402

REGISTER = "sha256:c2a0dd419c4cf19685258f7a83f6704dda1ef47deed71d8a7125a57b5dba4c2f"
MODULES = "sha256:6b19c705d43c556d51dee9063e4379fe03f5d1eb0a2fa3757d558c775da10450"
PRIOR = {
  "dev": dict(
    assembly="sha256:c73217a96784806593bbd9feeeba286631fcb11efc3eee891bbb7267ee1a765a",
    wiring="sha256:b2e755277f14713ede103c0807e2e761900acead6fbf72a51b0e401771477b4c",
    fixture="sha256:e6743864342c081248e4d7ef5d44ddc9687e136542f22480f0d46f38a0a30afb",
  ),
  "first": dict(
    assembly="sha256:9b1f0a8ca8e4b4e0e5eaf73d9e054ad2698e09b72d29a534d55323b7018c6cef",
    wiring="sha256:aa75c8816c8c420b96fb473029d3b89df7616a078034ef1eefa9d00344a3758f",
    fixture="sha256:0d27363df9dbbd17a0096c08e8453335f200432f4cc9e5f7673a794eb67c9a66",
  ),
  "second": dict(
    assembly="sha256:2707fd3debb44e636affe8653f1d5f5b52916a24c4bc2133da28eb7c95ba82df",
    wiring="sha256:95690651d4feb5815f1dc478727ca4a1774c8d82423ac5f84b4e6502aff24d44",
    fixture="sha256:e9a88d2d6e6cc0fa6d0b340caee0f3ed269af339168667eab71e830262f032b6",
  ),
}


def lock(home):
  policy = original.registration(home, REGISTER)
  path = home / "west/modules.json"
  check(
    file_sha(path) == MODULES and fingerprint(west.materialize(home)) == fingerprint(read(path)),
    "Different module records",
  )
  scripts = [Path(west.__file__), Path(__file__), HERE / "repair.md", HERE / "test_modules.py"]
  return dict(
    protocol="texsys.device.replay/1",
    registered=REGISTER,
    prior=PRIOR,
    deps=MODULES,
    scripts={f.name: file_sha(f) for f in scripts},
    native=cb.snapshot(home, live=True),
    evaluators={k: e["engine"] for k, e in policy["registry"]["models"].items()},
  )


def native(home, target):
  board, shield = target["board"], target["shield"]
  roots = ";".join(west.MOUNT + "/" + k for k in sorted(west.WEST))
  cmd = [
    "podman",
    "run",
    "--rm",
    "--network",
    "none",
    "--pull=never",
    "--read-only",
    "--cap-drop=all",
    "--security-opt=no-new-privileges",
    "--pids-limit",
    "128",
    "--memory",
    "896m",
    "--cpus",
    "1.5",
    "--tmpfs",
    "/tmp:rw,exec,size=240m",
    "--volume",
    str(home.parent / "corpus/zmk") + ":/zmk:ro",
    "--volume",
    str(home / "west/modules") + ":" + west.MOUNT + ":ro",
    "--volume",
    str(cb.BUNDLE) + ":/methods:ro",
    "--env",
    "EXTRA_ZEPHYR_MODULES=" + roots,
    cb.MACHINE,
    "uv",
    "run",
    "--locked",
    "--no-sync",
    "python",
    "-I",
    "/methods/native_read.py",
    board,
    shield,
  ]
  t = perf_counter()
  done = subprocess.run(cmd, capture_output=True, timeout=160)
  check(not done.returncode and len(done.stdout) <= 8 * 1024 * 1024, done.stderr.decode()[-500:] or "Build error")
  data = json.loads(done.stdout)
  check((data["board"], data["shield"]) == (board, shield), "Reassociated native output")
  return data, round(1000 * (perf_counter() - t), 3)


def comparison(home, old, fresh):
  if old["status"] != "pass" or fresh["status"] != "pass":
    return dict(before=old["status"], after=fresh["status"])
  before = west.canon(home, old)
  after = west.canon(home, fresh)
  fields = ["command", "inputs", "code", "chosen", "host", "nodes", "binary", "layer_sizes", "documents"]
  fields_changed = [k for k in fields if fingerprint(before[k]) != fingerprint(after[k])]
  return dict(
    before="pass",
    after="pass",
    changed=fields_changed,
    attachments=[k for k in before["attachments"] if before["attachments"][k] != after["attachments"].get(k)],
    normalized=sorted(k for k in old["documents"] if west.dependency(k) != k),
  )


def compile_set(home, phase, label, instructions, policy, parallel):
  current, items = cb.verified(home, phase, phase + "-compiled", PRIOR[phase]["assembly"])
  root = home / "west" / label / phase
  root.mkdir(parents=True, exist_ok=True)

  def one(code):
    old = current["entries"][code]
    path = root / "data" / (code + ".json")
    if not path.exists():
      data, ms = native(home, old["target"])
      cb.ledger.write(path, dict(policy=instructions, previous=old["seal"], output=data, ms=ms))
    row = read(path)
    check(row["policy"] == instructions and row["previous"] == old["seal"], "Changed input")
    data = row["output"]
    canonical = west.canon(home, data)
    check(data["board"] == old["target"]["board"] and data["shield"] == old["target"]["shield"], "Unplanned target")
    return dict(
      group=old["group"],
      file=old["file"],
      target=old["target"],
      status=data["status"],
      seal=file_sha(path),
      content=fingerprint(canonical),
      original=fingerprint(data),
      ms=row["ms"],
      difference=comparison(home, items[code], data),
      includes={p: s for p, s in canonical.get("documents", {}).items() if p.startswith(west.MOUNT + "/")},
    )

  entries = {}
  t = perf_counter()
  with ThreadPoolExecutor(max_workers=parallel) as pool:
    for i, (key, data) in enumerate(zip(current["entries"], pool.map(one, current["entries"]), strict=True), 1):
      entries[key] = data
      if i % 15 == 0:
        print(phase, i, len(current["entries"]), flush=True)
  stamp = root / "receipt.json"
  duration = read(stamp)["ms"] if stamp.exists() else round(1000 * (perf_counter() - t), 3)
  content = fingerprint({k: v["original"] for k, v in entries.items()})
  doc = dict(entries=entries, phase=phase, plan=current["plan"], policy=instructions, outputs=content, ms=duration)
  check(fingerprint(policy) == fingerprint(read(home / "west/policy.json")), "Policy changed")
  print(phase, Counter(row["status"] for row in entries.values()), content, sign(stamp, doc), duration, flush=True)


def reader(home, phase, track, label, instructions, policy, receipt):
  root = home / "west" / label / phase
  check(file_sha(root / "receipt.json") == receipt, "Altered run")
  record = read(root / "receipt.json")
  plan = read(home / (phase + "-compiled") / "plan.json")
  base = read(home / (phase + "-compiled") / "receipt.json")
  check(
    file_sha(home / (phase + "-compiled") / "receipt.json") == PRIOR[phase]["assembly"]
    and record["policy"] == instructions
    and record["phase"] == phase
    and record["plan"] == file_sha(home / (phase + "-compiled") / "plan.json")
    and base["entries"].keys() == record["entries"].keys(),
    "Wrong population",
  )
  data = {}
  for k, entry in record["entries"].items():
    path = root / "data" / (k + ".json")
    check(file_sha(path) == entry["seal"], "Changed technical evidence")
    value = read(path)
    old = base["entries"][k]
    check(
      value["policy"] == instructions
      and value["previous"] == old["seal"]
      and fingerprint(value["output"]) == entry["original"]
      and all(old[s] == entry[s] for s in ("file", "group", "target")),
      "Changed member",
    )
    data[k] = west.canon(home, value["output"])
  check(
    fingerprint({k: v["original"] for k, v in record["entries"].items()}) == record["outputs"],
    "Changed build population",
  )
  viewer = ds.Reading(track, policy, cb.ledger.verify(home, cb.COHORT), plan["groups"], record, data)
  return viewer, record


def compare(home, part, track, instructions, spec, pair):
  driver, first = reader(home, part, track, "one", instructions, spec, pair[0])
  again, second = reader(home, part, track, "two", instructions, spec, pair[1])
  check(first["outputs"] == second["outputs"], "Native repeat mismatch")
  root = home / "west" / (part + "-" + track)
  inputs = original.source(home, part)
  _, previous, former = original.recover(home, part, track, PRIOR[part][track])
  if not root.exists():
    groups.build(driver, inputs, root)
  with TemporaryDirectory(dir=home / "west") as temp:
    cold = groups.build(again, inputs, Path(temp) / "fresh")
  groups.trusted(driver, inputs, root, cold["content"])
  check(not cold["decisions"].get("error"), "Publication error")
  report = read(root / "projection/report.json")
  before = previous["projections"]
  check(report["sources"].keys() == before["sources"].keys(), "Missing family")
  rows = {}
  for k in driver.plan:
    name = groups.name(k)
    old = before["sources"][name]
    revised = report["sources"][name]
    check(old["raw"] == revised["raw"], "Changed input group")
    states = {}
    for tag, collection, folder in (("old", old, former), ("current", revised, root)):
      states[tag] = {}
      for o in collection["objects"]:
        key = o["member"]
        data = read(folder / "projection/data" / o["file"])
        states[tag][key] = dict(
          observed=fingerprint(data["body"]["facts"]), status=o["admission"], form=o["form"], cause=o["blocker"]
        )
    shared = states["old"].keys() & states["current"].keys()
    differences = [n for n in sorted(shared) if states["old"][n] != states["current"][n]]
    rows[k] = dict(
      before=old["status"],
      after=revised["status"],
      cause=revised.get("blocker"),
      different=differences,
      lost=sorted(states["old"].keys() - shared),
      **states,
    )
  t = read(root / "timing.json")
  proof = dict(
    format="texsys.device.reissued/1",
    part=part,
    track=track,
    policy=instructions,
    assembly=pair,
    main=file_sha(root / "receipt.json"),
    engine=fingerprint(raw.freeze(driver)),
    stamp=cold["content"],
    before=PRIOR[part][track],
    stats={k: v for k, v in report.items() if k != "sources"},
    summary=read(root / "batch/release/summary.json") if (root / "batch").exists() else None,
    timing=t["total_ms"],
    rows=rows,
  )
  print(part, track, proof["stats"], sign(home / "west" / ("study-" + part + "-" + track + ".json"), proof), flush=True)


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=["freeze", "one", "two", "compare"])
  p.add_argument("policy", nargs="?")
  p.add_argument("--workers", type=int, choices=range(1, 5), default=3)
  p.add_argument("--receipts", nargs=6)
  a = p.parse_args()
  home = a.home.resolve()
  doc = home / "west/policy.json"
  contract = lock(home)
  if a.action == "freeze":
    print(sign(doc, contract))
    return
  check(file_sha(doc) == a.policy and fingerprint(read(doc)) == fingerprint(contract), "Changed registration")
  for i, phase in enumerate(cb.STAGES):
    if a.action == "compare":
      for family in ds.ENGINES:
        compare(home, phase, family, a.policy, contract, a.receipts[2 * i : 2 * i + 2])
    else:
      compile_set(home, phase, a.action, a.policy, contract, a.workers)
  check(lock(home) == contract, "Binding changed during batch")


if __name__ == "__main__":
  main()
