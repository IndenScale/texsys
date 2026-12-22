"""Compile qualified designs into the pinned Harbor runner and an isolated verifier. No selectable plugins."""

from __future__ import annotations
from pathlib import Path
import re

from texsys.environments.contracts import SOURCE_FILES
from texsys.evidence import canonical_json_digest as fingerprint
from harbor_pack import (
  ROOT,
  LEGACY,
  DatasetManifest,
  DatasetTaskRef,
  Packager,
  Task,
  task_config,
  copy,
  put,
  runner,
  inventory,
)
from questions import public
import qualified

PINS = {
  "docker.io/library/python:3.12-slim": "docker.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
  "docker.io/astral/uv:0.13.9": "docker.io/astral/uv@sha256:3c427f748c40dc9fc439a497f48dea59d2386cb02937e49f2399aaba1de8028a",
}
CONTRACT = """The file /work/public/record.json contains the available geometry or equipment under observed
and the prescribed study conditions under study. The initial design fails. Write a replacement
as a JSON object with the sole key "plan", without approval or score declarations.
Use /work/out/design.json and the local /work/public/check.sh for feedback.
In a model API, use the specified submission envelope. The runtime writes the file.
The separate verifier grades hard constraints before efficiency or optimality.
"""


def record(profile, domain, code, title, initial):
  data = public(profile, initial, title, code)
  return dict(data, domain=domain)


def runtime(env):
  for name in ("pyproject.toml", "uv.lock"):
    copy(LEGACY / "runtime" / name, env / name)
  template = (LEGACY / "runtime/Containerfile").read_text()
  for name, tag in PINS.items():
    if template.count(name) != 1:
      raise ValueError("Unexpected runtime definition")
    template = template.replace(name, tag)
  put(env / "Dockerfile", template)


def bundle(root, tasks, pin, *, project, version, title, kernel, checker, instruction):
  if not tasks:
    return None
  modules = [Path(m.__file__) for m in (kernel, checker)]
  if len(set(modules)) != 2 or not all(
    re.fullmatch(r"[a-z][a-z0-9_]*\.py", p.name) and p.parent.is_relative_to(ROOT / "tools/environment_factory")
    for p in modules
  ):
    raise ValueError("Runtime must use the trusted laboratory closure")
  manifest = DatasetManifest(
    dataset=dict(name="texsys/" + project, version=version + "-" + pin[7:23], description=title)
  )
  records = {}
  for item in sorted(tasks, key=lambda x: x["name"]):
    name = item["name"]
    if name in records or not re.fullmatch(r"[a-z][a-z0-9-]{3,48}", name):
      raise ValueError("Unsafe or duplicate identity")
    profile = item["profile"]
    task = root / "tasks" / name
    env = task / "environment"
    runtime(env)
    pub = env / "public"
    protected = task / "tests"
    for home in (pub, protected):
      for key in SOURCE_FILES:
        copy(ROOT / "src/texsys" / key, home / "src/texsys" / key)
      copy(Path(qualified.__file__), home / "qualified.py")
      copy(modules[0], home / modules[0].name)
      put(home / "contract.json", profile)
      entry = f"from qualified import main\nimport {modules[0].stem}\n"
      k = modules[0].stem
      if home == protected:
        copy(modules[1], home / modules[1].name)
        entry += f"import {modules[1].stem}\n"
        k += ", " + modules[1].stem
        put(home / "certificate.json", item["certificate"])
      put(home / "score.py", entry + f"main({k})")
    put(pub / "record.json", item["record"])
    put(pub / "check.sh", runner("/work/public"), mode=0o755)
    put(protected / "test.sh", runner("/tests", True), mode=0o755)
    put(task / "solution/design.json", item["choices"]["reference"])
    put(task / "solution/solve.sh", "#!/bin/sh\nset -eu\ncp /solution/design.json /work/out/design.json\n", mode=0o755)
    put(task / "instruction.md", "# " + name + "\n\n" + instruction(item["record"]) + "\n\n" + CONTRACT)
    image = "localhost/texsys/transfer:" + fingerprint(inventory(env))[7:31]
    text = task_config(dict(item["record"], name=name), image)
    if text.count('version = "1.0.0"') != 1:
      raise ValueError("Unknown task template")
    put(task / "task.toml", text.replace('version = "1.0.0"', f'version = "{version}-{profile["digest"][7:23]}"'))
    job = Task(task)
    if (
      job.config.environment.network_mode.value != "no-network"
      or job.config.verifier.environment_mode.value != "separate"
    ):
      raise ValueError("Isolation drift")
    manifest.tasks.append(DatasetTaskRef(name=job.name, digest="sha256:" + Packager.compute_content_hash(task)[0]))
    records[name] = dict(contract=profile["digest"], image=image, controls=item["controls"])
  put(root / "dataset.toml", manifest.to_toml())
  put(root / "qa.json", dict(receipt=pin, results=records))
  return dict(classes=len(records), content=fingerprint(inventory(root)))
