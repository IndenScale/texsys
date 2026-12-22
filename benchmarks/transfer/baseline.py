"""直接重放封存的旧生成器，区分资料没有消费入口与原算例回归失败。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def sha(path):
  with path.open("rb") as stream:
    return hashlib.file_digest(stream, "sha256").hexdigest()


def validate(root, manifest):
  inventory = root.parent / "transfer-freeze.txt"
  if "sha256:" + sha(inventory) != manifest["snapshot"]:
    raise ValueError("Frozen inventory changed.")
  expected = {}
  for row in inventory.read_text().splitlines():
    digest, rel = row.split("  ./", 1)
    expected[rel] = digest
  files = {str(p.relative_to(root)): sha(p) for p in root.rglob("*") if p.is_file() and not p.is_symlink()}
  if not files or files != expected or any(p.is_symlink() for p in root.rglob("*")):
    raise ValueError("Snapshot differs.")
  return len(files)


def trial(root, directory, evidence_root):
  source = root / "benchmarks/engineering"
  runner = """
import hashlib,json,os,pathlib,sys
sys.path.insert(0,sys.argv[1])
import records
assert records.ROOT == pathlib.Path(sys.argv[2])
sources = pathlib.Path(sys.argv[3])
seen = set()
def capture(event,args):
  if event=='open' and isinstance(args[0],str):
    path=pathlib.Path(args[0]).resolve()
    if path.is_relative_to(sources):
      seen.add(str(path.relative_to(sources)))
sys.addaudithook(capture)
data = list(records.records())
digest = hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
print(json.dumps(dict(names=[v['name'] for v in data], digest=digest, read=sorted(seen))))
"""
  env = dict(os.environ, PYTHONPATH=str(root / "src"), PYTHONDONTWRITEBYTECODE="1")
  trial = subprocess.check_output(
    [sys.executable, "-B", "-P", "-c", runner, str(source), str(root), str(evidence_root)], cwd=directory, env=env
  )
  return json.loads(trial)


def run(root, corpus):
  manifest = json.loads((HERE / "sources.json").read_text())
  n = validate(root, manifest)
  regressions = {}
  env = dict(os.environ, PYTHONPATH=str(root / "src"), PYTHONDONTWRITEBYTECODE="1")
  for name in ("aidc-service", "keyboard-matrix"):
    ret = subprocess.check_output(
      [sys.executable, "-B", "-P", "-m", "texsys", "assess", "examples/" + name], cwd=root, env=env
    )
    info = json.loads(ret)
    if info["status"] != "pass" or info["observed"] != info["required"]:
      raise ValueError("Regression moved.")
    regressions[name] = info
  with TemporaryDirectory() as tmp:
    blank = trial(root, Path(tmp), corpus)
  archive = {"qmk": "qmk_firmware", "via": "keyboards", "zmk": "zmk"}
  entries = {}
  for item in manifest["subjects"]:
    kind = item["source"]
    if kind in archive:
      record = manifest["archives"][kind]
      path = corpus / archive[kind] / record["prefix"] / item["locator"]
      origin = record["commit"] + "/" + record["prefix"] + item["locator"]
    else:
      path = corpus / "pages" / (item["id"] + "." + kind)
      origin = sha(path)
    if not path.exists():
      raise FileNotFoundError(path)
    result = trial(root, path if path.is_dir() else path.parent, corpus)
    if result != blank or result["read"]:
      raise ValueError("Legacy generator uses sources; review task identities before classifying.")
    entries[item["id"]] = dict(origin=origin, read=[], bound_tasks=[], reason="no_source_entrypoint")
  validate(root, manifest)
  return dict(
    format="texsys.transfer.baseline/1",
    frozen=manifest["snapshot"],
    inventory=n,
    subjects=entries,
    regressions=regressions,
    builtin=blank,
    source_bound=0,
    source_manifest=sha(HERE / "sources.json"),
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("snapshot", type=Path)
  p.add_argument("sources", type=Path)
  p.add_argument("output", type=Path)
  args = p.parse_args()
  data = run(args.snapshot.resolve(), args.sources.resolve())
  args.output.parent.mkdir(exist_ok=True, parents=True)
  with args.output.open("x") as stream:
    json.dump(data, stream, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
    stream.write("\n")
  print(len(data["subjects"]), data["builtin"], data["source_bound"])
