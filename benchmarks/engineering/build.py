"""从双领域受锁项目生成原生 Harbor 任务，重建及复核摘要，不接触私有题库。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from harbor.models.dataset.manifest import DatasetManifest, DatasetTaskRef
from harbor.models.task.task import Task
from harbor.publisher.packager import Packager
from texsys.assessment import CORE
from texsys.dependencies import _package_members, lock_project
from texsys.evidence import canonical_json_digest, file_digest
from texsys.strict_json import load

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from records import ROOT, SOURCES, describe, instruction, records  # noqa: E402

VERSION = "1.0.0"


def put(path, data, *, mode=0o644):
  path.parent.mkdir(exist_ok=True, parents=True)
  raw = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
  path.write_text(raw.rstrip() + "\n", encoding="utf-8")
  path.chmod(mode)


def copy(source, path):
  if source.is_symlink():
    raise ValueError(source)
  path.parent.mkdir(exist_ok=True, parents=True)
  shutil.copyfile(source, path)
  path.chmod(0o644)


def kit(root, item):
  src = ROOT / "examples" / SOURCES[item["domain"]]
  project = root / "examples/review"
  put(root / "record.json", describe(item))
  put(project / "src/brief.json", item["brief"])
  put(project / "assets/.gitkeep", "")
  for f in ("texsys.toml", "texsys.lock"):
    copy(src / f, project / f)
  for dep in lock_project(src, check=True).packages:
    if dep.root != ROOT / "packages" / dep.name:
      raise ValueError("Unexpected package source.")
    for file in _package_members(dep.root):
      copy(dep.root / file, root / "packages" / dep.name / file)
  for name in [*(f"{module}.py" for module in CORE), "assets/distribution-policy.json"]:
    copy(ROOT / "src/texsys" / name, root / "src/texsys" / name)
  copy(HERE / "score.py", root / "score.py")
  lock_project(project, check=True)


def task_config(item, image):
  resources = item["resources"]
  return f"""schema_version = "1.4"
artifacts = [{{source="/work/out/design.json", destination="design.json"}}]

[task]
name = "texsys/{item['name']}"
version = "{VERSION}"

[metadata]
category = "physical-engineering"
track = "{item['domain']}"
stage = "{item['kind']}"

[environment]
docker_image = "{image}"
network_mode = "no-network"
cpus = {resources['cpus']}
memory_mb = {resources['memory_mb']}

[agent]
timeout_sec = {resources['agent_s']}.0

[verifier]
environment_mode = "separate"
timeout_sec = {resources['verifier_s']}.0
"""


def runner(root, verifier=False):
  logs = " --logs /logs/verifier" if verifier else ' "$@"'
  return f"""#!/bin/sh
set -eu
cd {root}
export PYTHONPATH="{root}/src" PYTHONDONTWRITEBYTECODE=1
exec uv run --offline --locked --project /opt/runtime python -B {root}/score.py{logs}
"""


def quality_control(path, item):
  """Run the packaged, isolated scorer on a positive, a null, the starting state and a forged assertion."""
  public = path / "environment/public"
  outcomes = {}
  with TemporaryDirectory() as temp:
    root = Path(temp)
    for name, design in (("oracle", item["solution"]), ("null", None), ("start", item["initial"]),
                         ("self_report", {**item["solution"], "status": "pass"})):
      target = root / "submission.json"
      put(target, design if design is not None else "")
      out = root / name
      command = ["uv", "run", "--locked", "--project", str(HERE / "runtime"), "python", "-B",
                 str(path / "tests/score.py"), "--candidate", str(target), "--logs", str(out)]
      env = dict(os.environ, PYTHONPATH=str(path / "tests/src"), PYTHONDONTWRITEBYTECODE="1")
      for flag in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_RUN_RECURSION_DEPTH"):
        env.pop(flag, None)
      result = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True, timeout=60)
      if result.returncode:
        raise RuntimeError(result.stderr)
      row = load(out / "checks.json")
      if row["reward"] != int(name == "oracle"):
        raise ValueError((item["name"], name, row["status"], row.get("issue"), row.get("limits")))
      outcomes[name] = {k: row.get(k) for k in ("reward", "status", "candidate", "report_digest")}
    if load(public / "record.json") != describe(item):
      raise ValueError("Public task differs from its frozen record.")
  return outcomes


def build(dest):
  dest = dest.resolve()
  dest.mkdir(parents=True, exist_ok=False)
  manifest = DatasetManifest(dataset={"name": "texsys/physical-review", "version": VERSION,
                                     "description": "Locked engineering design and qualification"})
  qa = {}
  for item in records():
    path = dest / "tasks" / item["name"]
    env = path / "environment"
    kit(env / "public", item)
    put(env / "public/check.sh", runner("/work/public"), mode=0o755)
    kit(path / "tests", item)
    put(path / "tests/test.sh", runner("/tests", True), mode=0o755)
    put(path / "solution/design.json", item["solution"])
    put(path / "solution/solve.sh", "#!/bin/sh\nset -eu\ncp /solution/design.json /work/out/design.json", mode=0o755)
    for name in ("pyproject.toml", "uv.lock", "Containerfile"):
      copy(HERE / "runtime" / name, env / ("Dockerfile" if name == "Containerfile" else name))
    identity = canonical_json_digest({p.relative_to(env).as_posix(): file_digest(p)
                                     for p in sorted(env.rglob("*")) if p.is_file()})
    image = "localhost/texsys/review:" + identity.split(":")[1][:20]
    put(path / "task.toml", task_config(item, image))
    put(path / "instruction.md", instruction(item))
    qa[item["name"]] = quality_control(path, item)
    task = Task(path)
    if task.config.verifier.environment_mode.value != "separate" or task.config.environment.network_mode.value != "no-network":
      raise ValueError("Task lacks isolation.")
    digest, _ = Packager.compute_content_hash(path)
    manifest.tasks.append(DatasetTaskRef(name=task.name, digest="sha256:" + digest))
  put(dest / "dataset.toml", manifest.to_toml())
  put(dest / "qa.json", qa)
  verify(dest)


def verify(dest, images=False):
  dest = dest.resolve()
  manifest = DatasetManifest.from_toml_file(dest / "dataset.toml")
  expected = {item["name"] for item in records()}
  if not manifest.tasks or len(manifest.tasks) != len(expected) or {r.short_name for r in manifest.tasks} != expected:
    raise ValueError("Incomplete task inventory.")
  if {p.name for p in (dest / "tasks").iterdir()} != expected:
    raise ValueError("Unexpected files in task inventory.")
  for entry in manifest.tasks:
    task_path = dest / "tasks" / entry.short_name
    if any(path.is_symlink() for path in task_path.rglob("*")):
      raise ValueError("Linked files in task.")
    if "sha256:" + Packager.compute_content_hash(task_path)[0] != entry.digest:
      raise ValueError("Task bytes have changed: " + entry.name)
    task = Task(task_path)
    if task.name != entry.name:
      raise ValueError("Task identity mismatch.")
    if images:
      env = task_path / "environment"
      image = task.config.environment.docker_image
      if not image.startswith("localhost/texsys/review:"):
        raise ValueError("Unexpected image namespace.")
      subprocess.run(["podman", "build", "-t", image, "-f", str(env / "Dockerfile"), str(env)], check=True)
  print(json.dumps({"tasks": len(manifest.tasks), "manifest": hashlib.sha256((dest/"dataset.toml").read_bytes()).hexdigest(),
                    "dataset": manifest.compute_content_hash()}))


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("action", choices=("build", "verify", "images"))
  parser.add_argument("directory", type=Path)
  args = parser.parse_args()
  if args.action == "build":
    build(args.directory)
  else:
    verify(args.directory, args.action == "images")
