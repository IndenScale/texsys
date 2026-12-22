"""Compile a trusted transfer run into isolated Harbor tasks; verify using re-generation outside the submitted tree."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from harbor.models.dataset.manifest import DatasetManifest, DatasetTaskRef
from harbor.models.task.task import Task
from harbor.publisher.packager import Packager

from texsys.environments.contracts import SOURCE_FILES, compile_contract
from texsys.environments.verify import evaluate
from texsys.environments.diagnostics import compose
from texsys.evidence import canonical_json_digest, file_digest
from texsys.strict_json import load
from questions import public, instruction

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LEGACY = HERE.parent / "engineering"
sys.path.insert(0, str(LEGACY))
from build import copy, put, runner, task_config  # noqa: E402


def inventory(directory):
  if not directory.is_dir() or directory.is_symlink():
    raise ValueError("Real directory required.")
  items = {}
  for path in directory.rglob("*"):
    name = path.relative_to(directory).as_posix()
    if path.is_symlink() or not (path.is_file() or path.is_dir()) or path.is_file() and path.stat().st_nlink != 1:
      raise ValueError("Linked artifact or special file: " + name)
    items[name] = [file_digest(path), path.stat().st_mode & 0o111] if path.is_file() else None
  return items


def source_cases(compiled, receipt, *, selection="all"):
  report = load(compiled / "report.json")
  if report["selected"] != selection or report["semantic_digest"] != receipt:
    raise ValueError("An external receipt for the complete study is required.")
  clock_fields = {"native_s"} if report.get("format") == "texsys.native.transfer/1" else set()
  semantic = {
    code: {k: v for k, v in r.items() if not k.endswith("_ms") and k not in clock_fields}
    for code, r in report["subjects"].items()
  }
  if canonical_json_digest(semantic) != receipt:
    raise ValueError("Study rows differ from the receipt.")
  for code, row in sorted(report["subjects"].items()):
    if row["stage"] != "verified":
      continue
    base = compiled / code
    origin = load(base / "source.json")
    lineage = origin["lineage"]
    if canonical_json_digest(origin["evidence"]) != lineage["evidence"]:
      raise ValueError("Untraceable extraction.")
    for family, checksum in row["tasks"].items():
      folder = base / family
      if family.startswith("diagnose-"):
        variant = family.removeprefix("diagnose-")
        if variant not in row["tasks"]:
          raise ValueError("Missing prerequisite")
        profile = compose(variant, origin["facts"], lineage, load(base / variant / "reference.json"))
      else:
        profile = compile_contract(family, origin["facts"], lineage)
      if profile != load(folder / "contract.json") or checksum != profile["digest"]:
        raise ValueError("Stale contract.")
      reference = load(folder / "reference.json")
      alternate = load(folder / "alternative.json")
      if reference == alternate:
        raise ValueError("Expected independent controls.")
      cases = {}
      for name, target, design in [
        ("reference", "pass", reference),
        ("alternative", "pass", alternate),
        ("initial", "fail", load(folder / "initial.json")),
        ("absent", "indeterminate", None),
        ("forged", "fail", dict(reference, status="pass")),
        ("invalid", "error", []),
      ]:
        raw = json.dumps(design).encode() if design is not None else b""
        result = evaluate(profile, raw)
        if result["status"] != target or result["reward"] != int(target == "pass"):
          raise ValueError((code, name, result["status"]))
        cases[name] = {k: result[k] for k in ("status", "reward", "digest", "candidate", "metrics")}
      for key, tag in [("reference", "primary"), ("alternative", "alternative")]:
        if cases[key]["metrics"] != row["qa"][family][tag]:
          raise ValueError("Solution quality no longer matches study.")
      yield (
        code.lower() + "-" + family,
        profile,
        public(profile, load(folder / "initial.json"), row["label"], code),
        reference,
        cases,
      )


def build(destination, compiled, receipt, track="primary"):
  return materialize(destination, source_cases(compiled, receipt), receipt, track, "4.0.0")


def materialize(destination, cases_to_issue, receipt, track, version):
  if track not in ("primary", "diagnostics"):
    raise ValueError("Unknown task track")
  destination.mkdir(exist_ok=False, parents=True)
  ds = DatasetManifest(
    dataset={
      "name": "texsys/engineering-transfer" if track == "primary" else "texsys/engineering-diagnostics",
      "version": version,
      "description": "Evidence-bound commissioning, allocation and topology design",
    }
  )
  qa = {}
  for name, profile, record, oracle, cases in cases_to_issue:
    if (profile["recipe"]["family"] == "diagnose") != (track == "diagnostics"):
      continue
    base = destination / "tasks" / name
    env = base / "environment"
    public_dir = env / "public"
    for folder in [public_dir, base / "tests"]:
      for mod in SOURCE_FILES:
        copy(ROOT / "src/texsys" / mod, folder / "src/texsys" / mod)
      put(folder / "contract.json", profile)
      copy(HERE / "score.py", folder / "score.py")
    put(public_dir / "record.json", record)
    put(public_dir / "check.sh", runner("/work/public"), mode=0o755)
    put(base / "tests/test.sh", runner("/tests", True), mode=0o755)
    put(base / "solution/design.json", oracle)
    put(base / "solution/solve.sh", "#!/bin/sh\nset -eu\ncp /solution/design.json /work/out/design.json", mode=0o755)
    for key in ("pyproject.toml", "uv.lock"):
      copy(LEGACY / "runtime" / key, env / key)
    template = (LEGACY / "runtime/Containerfile").read_text()
    template = template.replace(
      "docker.io/library/python:3.12-slim",
      "docker.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
    )
    template = template.replace(
      "docker.io/astral/uv:0.13.9",
      "docker.io/astral/uv@sha256:3c427f748c40dc9fc439a497f48dea59d2386cb02937e49f2399aaba1de8028a",
    )
    put(env / "Dockerfile", template)
    image = "localhost/texsys/transfer:" + canonical_json_digest(inventory(env)).split(":")[1][:24]
    put(
      base / "task.toml",
      task_config(dict(record, name=name), image).replace('version = "1.0.0"', f'version = "{version}"'),
    )
    put(base / "instruction.md", instruction(name, record))
    task = Task(base)
    if (
      task.config.environment.network_mode.value != "no-network"
      or task.config.verifier.environment_mode.value != "separate"
    ):
      raise ValueError("Unexpected Harbor trust boundary.")
    content, _ = Packager.compute_content_hash(base)
    ds.tasks.append(DatasetTaskRef(name=task.name, digest="sha256:" + content))
    qa[name] = dict(contract=profile["digest"], controls=cases, image=image)
  if not qa:
    raise ValueError("Empty study.")
  put(destination / "dataset.toml", ds.to_toml())
  put(destination / "qa.json", dict(receipt=receipt, results=qa))
  return qa


def execute(action, directory, compiled, receipt, track="primary"):
  if action == "build":
    build(directory, compiled, receipt, track)
  with TemporaryDirectory() as td:
    expected = Path(td) / "dataset"
    qa = build(expected, compiled, receipt, track)
    if inventory(directory) != inventory(expected):
      raise ValueError("Dataset bytes or paths differ from an independent re-build.")
  if action == "images":
    for name, row in qa.items():
      folder = directory / "tasks" / name / "environment"
      subprocess.run(
        [
          "podman",
          "build",
          "--pull=never",
          "--quiet",
          "-t",
          row["image"],
          "-f",
          str(folder / "Dockerfile"),
          str(folder),
        ],
        check=True,
        timeout=260,
      )
  print(
    json.dumps(
      dict(
        tasks=len(qa),
        manifest=file_digest(directory / "dataset.toml"),
        files=canonical_json_digest(inventory(directory)),
      ),
      sort_keys=True,
    )
  )


if __name__ == "__main__":
  cli = argparse.ArgumentParser(description=__doc__)
  cli.add_argument("action", choices=("build", "verify", "images"))
  cli.add_argument("compiled", type=Path)
  cli.add_argument("directory", type=Path)
  cli.add_argument("--receipt", required=True)
  cli.add_argument("--track", choices=("primary", "diagnostics"), default="primary")
  args = cli.parse_args()
  execute(args.action, args.directory, args.compiled, args.receipt, args.track)
