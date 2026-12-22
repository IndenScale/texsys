"""Build the upstream Zephyr DTS component for all members. No keyboard source selects a compiler."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import re
import subprocess
import sys
from time import perf_counter

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import families as ledger  # noqa:E402
from families import LAB, STAGES, check, file_sha, fingerprint, read, write  # noqa:E402

COHORT = "sha256:719a6db70b67af1792b23560c467459fc18478396632d45cfa1fc8046a5df61e"
IMAGE = "localhost/texsys/device-tree:29-b"
MACHINE = "2364c79b8639eeeb82e7ab84d38f63684e5accf88530723864523423e790b00b"
OLD = {
  "dev": "sha256:31b55c09e4eeac08bb0869e6e41d2972fb8c27c98453cb2ea120b2052f00698f",
  "first": "sha256:017b8f30d4e2c3c7f3b6020620b1ad6f48309c45c24830d20a90862c1e0c8367",
  "second": "sha256:11aad3a766fe7b0f5638bc6478a085c9e1c6363993768dc1873089331d4d6ece",
}
FACTORY = LAB.parents[1] / "tools/environment_factory/device_tree"
BUNDLE = FACTORY / "native"
SCRIPT_FILES = [
  "native_read.py",
  "addresses.c",
  "Containerfile",
  "CMakeLists.txt",
  "pyproject.toml",
  "uv.lock",
  "debian.sha256",
]


def seal(path, value):
  if not path.exists():
    write(path, value)
  check(fingerprint(read(path)) == fingerprint(value), "Cannot overwrite an attestation")
  return file_sha(path)


def snapshot(root, *, live=False):
  if live:
    check(
      subprocess.check_output(["podman", "image", "inspect", "--format", "{{.Id}}", IMAGE], text=True).strip()
      == MACHINE,
      "Unregistered compiler image",
    )
  check(all(file_sha(root / ("old-" + s) / "receipt.json") == p for s, p in OLD.items()), "Legacy results changed")
  return dict(
    cohort=COHORT,
    source=ledger.ARCHIVE,
    framework=ledger.TOOL,
    machine=MACHINE,
    original=OLD,
    code=file_sha(Path(__file__)),
    files={f: file_sha(BUNDLE / f) for f in SCRIPT_FILES},
  )


def preference(v):
  # One common controller in the upstream local-build guide, then prefer BLE+USB.
  return v["id"] != "nice_nano//zmk", "ble" not in v["outputs"], "usb" not in v["outputs"], v["id"]


def options(registry, source, phase):
  def metadata(name):
    path = source / name
    check(file_sha(path) == registry["metadata"][name]["seal"], "Broken hardware declaration")
    return yaml.safe_load(path.read_bytes())

  controllers = [metadata(name) for name, v in registry["metadata"].items() if v["kind"] == "board" and not v["keys"]]
  rows = {}
  for key, entry in sorted(registry["records"].items()):
    if entry["phase"] != phase:
      continue
    groups = {}
    for name in entry["labels"]:
      doc = metadata(name)
      siblings = doc.get("siblings") or [doc["id"]]
      candidates = []
      if entry["kind"] == "shield":
        ports = set(doc.get("requires", []))
        candidates = [v for v in controllers if ports and ports <= set(v.get("exposes", []))]
        candidates = [v["id"] for v in sorted(candidates, key=preference)]
        active = [(candidates[0], k) for k in siblings] if candidates else []
      else:
        active = [(k, "") for k in siblings]
      check(len(set(siblings)) == len(siblings) and name not in groups, "Duplicate member")
      groups[name] = dict(boards=candidates, targets=[dict(board=k, shield=v) for k, v in active], parts=siblings)
    rows[key] = groups
  return rows


def invoke(source, target):
  values = [target["board"], target["shield"]]
  check(values[0] and all(re.fullmatch(r"[A-Za-z0-9_.@/-]*", k) and ".." not in k for k in values), "Unsafe name")
  argv = [
    "podman",
    "run",
    "--rm",
    "--pull=never",
    "--network",
    "none",
    "--read-only",
    "--cap-drop=all",
    "--pids-limit",
    "128",
    "--security-opt=no-new-privileges",
    "--memory",
    "896m",
    "--cpus",
    "1.5",
    "--tmpfs",
    "/tmp:rw,exec,size=240m",
    "-v",
    str(source) + ":/zmk:ro",
    "-v",
    str(BUNDLE) + ":/methods:ro",
    MACHINE,
    "uv",
    "run",
    "--locked",
    "--no-sync",
    "python",
    "-I",
    "/methods/native_read.py",
    *values,
  ]
  start = perf_counter()
  done = subprocess.run(argv, capture_output=True, timeout=160)
  check(
    done.returncode == 0 and len(done.stdout) <= 8 * 1024 * 1024, done.stderr.decode()[-1900:] or "Native worker failed"
  )
  result = json.loads(done.stdout)
  check(result["board"] == values[0] and result["shield"] == values[1], "Incorrect scope")
  return result, round((perf_counter() - start) * 1000, 3)


def run(home, phase, label, parallel):
  pool = ledger.verify(home, COHORT)
  source = home.parent / "corpus/zmk"
  ledger.roster.materialize(source.with_suffix(".tgz"), source, ledger.REV)
  engine = snapshot(home, live=True)
  roster = options(pool, source, phase)
  plan = dict(format="texsys.zephyr.build/1", phase=phase, closure=engine, groups=roster)
  index = {}
  for key, group in roster.items():
    for name, item in group.items():
      for target in item["targets"]:
        code = fingerprint([key, name, target])[7:31]
        check(code not in index, "Duplicate build")
        index[code] = dict(group=key, file=name, target=target)
  report = home / label
  report.mkdir(exist_ok=True)
  stamp = seal(report / "plan.json", plan)
  print(phase, len(roster), len(index), stamp, flush=True)

  def one(spec):
    key, params = spec
    dest = report / "data" / (key + ".json")
    if not dest.exists():
      result, clock = invoke(source, params["target"])
      write(dest, dict(plan=stamp, parameters=params, output=result, ms=clock))
    data = read(dest)
    check(data["plan"] == stamp and data["parameters"] == params, "Bad replay")
    return dict(
      seal=file_sha(dest), content=fingerprint(data["output"]), ms=data["ms"], status=data["output"]["status"], **params
    )

  entries = {}
  start = perf_counter()
  with ThreadPoolExecutor(max_workers=parallel) as workers:
    for i, (k, line) in enumerate(zip(index, workers.map(one, index.items()), strict=True), 1):
      entries[k] = line
      if i % 10 == 0:
        print(i, len(index), flush=True)
  duration = round((perf_counter() - start) * 1000, 2)
  check(snapshot(home, live=True) == engine, "Compiler changed")
  ledger.roster.materialize(source.with_suffix(".tgz"), source, ledger.REV)
  digest = fingerprint({k: v["content"] for k, v in entries.items()})
  out = report / "receipt.json"
  old = read(out)["wall_ms"] if out.exists() else duration
  print(
    Counter(t["status"] for t in entries.values()),
    old,
    digest,
    seal(out, dict(phase=phase, plan=stamp, outputs=digest, entries=entries, wall_ms=old)),
    flush=True,
  )


def verified(home, phase, label, token):
  location = home / label
  receipt = location / "receipt.json"
  check(file_sha(receipt) == token, "Changed compiled set")
  results = read(receipt)
  source = home.parent / "corpus/zmk"
  plan = read(location / "plan.json")
  check(
    results["phase"] == plan["phase"] == phase
    and file_sha(location / "plan.json") == results["plan"]
    and plan["closure"] == snapshot(home)
    and plan["groups"] == options(ledger.verify(home, COHORT), source, phase),
    "Wrong plan",
  )
  compiled = {}
  wanted = {}
  for group, files in plan["groups"].items():
    for name, doc in files.items():
      for target in doc["targets"]:
        wanted[fingerprint([group, name, target])[7:31]] = dict(group=group, file=name, target=target)
  check(results["entries"].keys() == wanted.keys(), "Missing compiler result")
  for code, spec in results["entries"].items():
    path = location / "data" / (code + ".json")
    check(file_sha(path) == spec["seal"], "Unattested technical output")
    row = read(path)
    check(
      row["plan"] == results["plan"]
      and row["parameters"] == wanted[code]
      and all(row["parameters"][k] == spec[k] for k in wanted[code])
      and fingerprint(row["output"]) == spec["content"],
      "Reassigned build",
    )
    compiled[code] = row["output"]
  check(fingerprint({k: fingerprint(v) for k, v in compiled.items()}) == results["outputs"], "Build inventory differs")
  return results, compiled


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=STAGES)
  p.add_argument("label")
  p.add_argument("--workers", type=int, choices=(1, 2, 3, 4), default=2)
  a = p.parse_args()
  check(re.fullmatch("[a-z][a-z0-9-]+", a.label), "Use a simple output name")
  run(a.home.resolve(), a.phase, a.label, a.workers)
