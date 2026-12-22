"""Bind a prepared compiler output to Harbor using the existing runtime and separate verifier."""

from __future__ import annotations
import shutil
from bootstrap import LAB, HOME, ROOT
from harbor_pack import (
  Task,
  DatasetManifest,
  DatasetTaskRef,
  Packager,
  copy,
  put,
  runner,
  task_config,
  inventory,
  LEGACY,
  instruction,
)
from texsys.environments.contracts import SOURCE_FILES
from texsys.evidence import canonical_json_digest as fingerprint

PROMPT = """Plan non-overlapping commissioning tests on the listed subset of machines.
Each job occupies one entire period. Only the subset in observed is in scope.
A job's weight is the sum of the listed accelerator default power limits, in milliwatts.
This is a test planning budget, not measured draw or an upstream electrical capacity.
The arrays observed.weights and observed.exclusive follow the same job order.
Each integer in a job's exclusive list identifies one anonymized power distribution
unit needed by that test. Two simultaneous tests may not share such a resource.
The sum of weights in each period must be at most study.capacity mW.
Use zero-based integer period identifiers strictly below study.windows. Leave gaps if useful.
Minimize the number of distinct occupied periods after satisfying all requirements.
An overloaded period, a resource collision, a missing job, or any extra declaration is invalid.

Read /work/public/record.json. Replace the failing initial proposal. Save just
{"plan": [one period identifier per job in order]} in /work/out/design.json.
Run /work/public/check.sh to inspect the checks. In an agent API use the supplied
submission envelope and let the runtime write this file. Your quality score is
reported separately from binary feasibility. This exercise grants no operating authorization.
"""


def statement(name, record):
  if record["kind"] == "batch":
    return "# " + name + "\n\n" + PROMPT
  return instruction(name, record)


def package(base, name, profile, record, design, version):
  env = base / "environment"
  public = env / "public"
  batch = record["kind"] == "batch"
  for folder in [public, base / "tests"]:
    for module in SOURCE_FILES:
      copy(ROOT / "src/texsys" / module, folder / "src/texsys" / module)
    put(folder / "contract.json", profile)
    if batch:
      copy(HOME / "window.py", folder / "window.py")
    copy(HOME / "batch_score.py" if batch else LAB / "score.py", folder / "score.py")
  put(public / "record.json", record)
  put(public / "check.sh", runner("/work/public"), mode=0o755)
  put(base / "tests/test.sh", runner("/tests", True), mode=0o755)
  put(base / "solution/design.json", design)
  put(base / "solution/solve.sh", "#!/bin/sh\nset -eu\ncp /solution/design.json /work/out/design.json", mode=0o755)
  for f in ("pyproject.toml", "uv.lock"):
    copy(LEGACY / "runtime" / f, env / f)
  recipe = (LEGACY / "runtime/Containerfile").read_text()
  for target, pin in [
    (
      "docker.io/library/python:3.12-slim",
      "docker.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
    ),
    (
      "docker.io/astral/uv:0.13.9",
      "docker.io/astral/uv@sha256:3c427f748c40dc9fc439a497f48dea59d2386cb02937e49f2399aaba1de8028a",
    ),
  ]:
    if recipe.count(target) != 1:
      raise ValueError("Runtime template changed")
    recipe = recipe.replace(target, pin)
  put(env / "Dockerfile", recipe)
  image = "localhost/texsys/transfer:" + fingerprint(inventory(env))[7:31]
  put(
    base / "task.toml",
    task_config(dict(record, name=name), image).replace('version = "1.0.0"', f'version = "{version}"'),
  )
  put(base / "instruction.md", statement(name, record))
  task = Task(base)
  if (
    task.config.environment.network_mode.value != "no-network"
    or task.config.verifier.environment_mode.value != "separate"
  ):
    raise ValueError("Missing isolation")
  entry = DatasetTaskRef(name=task.name, digest="sha256:" + Packager.compute_content_hash(base)[0])
  return entry, image


def emit(root, bundle, receipt, track, previous=None):
  version = "8.0.0-" + receipt[7:23]
  catalog = DatasetManifest(
    dataset={
      "name": "texsys/inventory-" + track,
      "version": version,
      "description": "Scoped inventory and commissioning plans from reciprocal records",
    }
  )
  qa = {}
  reused = 0
  for name, profile, record, design, cases in sorted(bundle, key=lambda t: t[0]):
    if (record["kind"] == "diagnose") != (track == "diagnostics"):
      continue
    if name in qa:
      raise ValueError("Repeated assignment")
    base = root / "tasks" / name
    old = previous / "tasks" / name if previous else None
    if old and old.is_dir():
      # Each immutable member has a per-contract version. A batch version never enters a member path.
      from texsys.strict_json import load

      if (
        load(old / "tests/contract.json") != profile
        or load(old / "solution/design.json") != design
        or load(old / "environment/public/record.json") != record
      ):
        raise ValueError("Reused task identity under a changed contract")
      shutil.copytree(old, base)
      reused += 1
      entry = DatasetTaskRef(name=Task(base).name, digest="sha256:" + Packager.compute_content_hash(base)[0])
      img = "localhost/texsys/transfer:" + fingerprint(inventory(base / "environment"))[7:31]
    else:
      entry, img = package(base, name, profile, record, design, "8.0.0-" + profile["digest"][7:23])
    catalog.tasks.append(entry)
    qa[name] = dict(contract=profile["digest"], controls=cases, image=img)
  if qa:
    put(root / "dataset.toml", catalog.to_toml())
    put(root / "qa.json", dict(results=qa, receipt=receipt))
  return len(qa), reused
