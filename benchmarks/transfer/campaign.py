"""Build offline Harbor images and replay the recorded algorithm outputs. No fresh model inference."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import json
import os
from pathlib import Path
import subprocess

from publish import HERE, ROOT, TRACKS, fingerprint, file_digest, inventory, load, require, put
from audit import controls, audit
from texsys.environments.verify import evaluate

EVIDENCE = HERE / "evidence/transfer-5"


def image(task, name):
  env = task / "environment"
  require(
    name == "localhost/texsys/transfer:" + fingerprint(inventory(env)).split(":")[1][:24], "Unexpected image name"
  )
  args = [
    "podman",
    "build",
    "--pull=never",
    "--network=none",
    "--quiet",
    "-t",
    name,
    "-f",
    str(env / "Dockerfile"),
    str(env),
  ]
  subprocess.run(args, stdout=subprocess.DEVNULL, check=True, timeout=180)
  result = subprocess.run(
    ["podman", "image", "inspect", name, "--format", "{{.Id}}"], capture_output=True, text=True, check=True, timeout=50
  )
  return result.stdout.strip()


def images(dataset, folder, threads):
  qa = load(dataset / "qa.json")["results"]

  def make(key):
    img = qa[key]["image"]
    return (key, {"image": img, "id": image(dataset / "tasks" / key, img)})

  with ThreadPoolExecutor(max_workers=threads) as pool:
    built = {}
    for key, row in pool.map(make, sorted(qa)):
      built[key] = row
      if len(built) % 20 == 0:
        print(dataset.name, len(built), flush=True)
  put(folder / "images.json", built)
  return len(built)


def replay_inputs(dataset, root, trace, evidence=EVIDENCE):
  observed = load(evidence / "program-transfer.json")
  require(file_digest(evidence / "program-transfer.json") == file_digest(root / "report.json"), "Wrong run")
  require(not trace.exists(), "Never overwrite evidence")
  results = []
  for name, receipt in sorted(load(dataset / "qa.json")["results"].items()):
    task = dataset / "tasks" / name
    public = task / "environment/public"
    record = load(public / "record.json")
    contract = load(task / "tests/contract.json")
    key = record["code"] + "/" + contract["variant"]
    origin = observed["tasks"][key]
    require(
      fingerprint(record) == origin["record"] and contract["digest"] == origin["contract"] == receipt["contract"],
      "Wrong input",
    )
    item = dict(
      task=name,
      kind=record["kind"],
      instruction=file_digest(task / "instruction.md"),
      record=file_digest(public / "record.json"),
      turns=[],
      source=key,
      algorithm=origin["solution"],
      outcome=origin["status"],
      reward=0,
    )
    if origin["status"] == "action_error":
      require(not (root / "candidates" / key / "design.json").exists(), "Unexpected output")
    else:
      design = load(root / "candidates" / key / "design.json")
      raw = json.dumps(design, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
      report = evaluate(contract, raw.encode())
      require(
        report["digest"] == origin["score"]
        and report["status"] == origin["status"]
        and report["candidate"] == origin["candidate"],
        "Replay drift " + key,
      )
      put(trace / name / "1" / "design.json", raw)
      put(trace / name / "1" / "checks.json", report)
      item.update(
        submission=1, reward=report["reward"], turns=[{"status": report["status"], "candidate": report["candidate"]}]
      )
    results.append(item)
  body = dict(
    format="texsys.harbor.replay/1",
    model="frozen-program-reuse",
    manifest=file_digest(dataset / "dataset.toml"),
    source=file_digest(root / "report.json"),
    results=results,
  )
  put(trace / "run.json", body)
  controls(dataset, trace)
  return dict(Counter(row["outcome"] for row in results))


def verify_set(root, evidence=EVIDENCE):
  version = load(evidence / "dataset.json")
  require(fingerprint(inventory(root)) == version["fingerprint"], "Unverified dataset")
  return version["tasks"]


def invoke(dataset, folder, role, workers):
  job = folder / "jobs" / role
  require(not job.exists(), "Use a fresh job for replication")
  env = dict(os.environ, PYTHONPATH=str(ROOT / "benchmarks/engineering"), PYTHONDONTWRITEBYTECODE="1")
  cmd = [
    "uv",
    "run",
    "--locked",
    "--project",
    str(HERE / "publishing"),
    "harbor",
    "run",
    "--env",
    "podman",
    "--no-delete",
    "--no-force-build",
    "--path",
    str(dataset / "tasks"),
    "-n",
    str(workers),
    "--jobs-dir",
    str(job.parent),
    "--job-name",
    role,
  ]
  if role == "replay":
    cmd += ["-a", "replay:Replay", "--ak", "run=" + str(folder / "trace"), "--ak", "dataset=" + str(dataset)]
  else:
    cmd += ["-a", role]
  print(dataset.name, role, flush=True)
  with (folder / (role + ".log")).open("x") as log:
    subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True, env=env)


def run(action, root, folder, tracks, traces, workers, edition=5):
  evidence = HERE / "evidence" / ("transfer-" + str(edition))
  sizes = verify_set(root, evidence)
  for track in tracks:
    dataset = root / track
    dest = folder / track
    dest.mkdir(exist_ok=True, parents=True)
    if action == "prepare":
      print(track, replay_inputs(dataset, traces, dest / "trace", evidence), flush=True)
    elif action == "images":
      print(track, images(dataset, dest, min(3, workers)), flush=True)
    elif action == "audit":
      doc = audit(dataset, dest / "trace", *(dest / "jobs" / k for k in ("oracle", "nop", "replay")))
      put(dest / "receipt.json", doc)
      print(track, doc["trials"], {role: job["counts"] for role, job in doc["jobs"].items()}, flush=True)
    else:
      require(len(load(dest / "images.json")) == sizes[track], "Incomplete environment build")
      for role in ("oracle", "nop", "replay") if action == "run" else (action,):
        invoke(dataset, dest, role, workers)


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("action", choices=("prepare", "images", "oracle", "nop", "replay", "audit", "run"))
  p.add_argument("release", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--track", choices=TRACKS)
  p.add_argument("--reuse", type=Path)
  p.add_argument("--edition", type=int, choices=(5, 6), default=5)
  p.add_argument("--workers", type=int, choices=range(1, 7), default=3)
  a = p.parse_args()
  if a.action == "prepare" and not a.reuse:
    p.error("prepare needs --reuse")
  run(a.action, a.release.resolve(), a.out.resolve(), [a.track] if a.track else TRACKS, a.reuse, a.workers, a.edition)
