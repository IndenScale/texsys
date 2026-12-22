"""Execute a single immutable native loader per board in a dedicated, offline, read-only container."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from time import monotonic

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STUDY = ROOT / "benchmarks/transfer/native"
TAG = "localhost/texsys/kicad:9.0.2-fr2.6.0"
VERSION = "9.0.2+dfsg-1"


def file_hash(path):
  if not path.is_file() or path.is_symlink():
    raise ValueError(path)
  with path.open("rb") as f:
    h = sha256()
    while b := f.read(1024 * 1024):
      h.update(b)
    return "sha256:" + h.hexdigest()


def dump(path, doc):
  with path.open("x") as f:
    json.dump(doc, f, indent=2, ensure_ascii=False, allow_nan=False, sort_keys=True)
    f.write("\n")


def extension():
  pkg = HERE / ".venv/lib/python3.13/site-packages/kbplacer"
  if not pkg.is_dir():
    raise ValueError("Sync the locked native project")
  return pkg


def environment():
  addon = extension()
  check = subprocess.run(
    ["podman", "image", "inspect", "--format", "{{.Id}}", TAG], capture_output=True, text=True, check=True
  )
  image = check.stdout.strip().removeprefix("sha256:")
  if not re.fullmatch("[0-9a-f]{64}", image):
    raise ValueError("Not a content-addressable image")
  return dict(
    kicad=VERSION,
    image=image,
    adapter={p: file_hash(HERE / p) for p in ["uv.lock", "pyproject.toml", "observe.py", "read_boards.py"]},
    plugin={str(p.relative_to(addon)): file_hash(p) for p in sorted(addon.rglob("*.py"))},
    study={p: file_hash(STUDY / p) for p in ["sources.json", "protocol.md", "collect.py"]},
  )


def launch(board, image, out):
  cmd = [
    "podman",
    "run",
    "--pull=never",
    "--rm",
    "--network",
    "none",
    "--read-only",
    "--cap-drop=all",
    "--security-opt=no-new-privileges",
    "--cpus",
    "2",
    "--memory",
    "3600m",
    "--pids-limit",
    "100",
    "--ulimit",
    "core=0:0",
    "--tmpfs",
    "/tmp:rw,nosuid,nodev,size=1200m",
    "-v",
    str(HERE / "observe.py") + ":/bridge/observe.py:ro",
    "-v",
    str(extension()) + ":/addons/kbplacer:ro",
    "-v",
    str(board) + ":/input/design.kicad_pcb:ro",
    "-v",
    str(out) + ":/work",
    "-e",
    "HOME=/tmp/home",
    "-e",
    "PYTHONPATH=/addons",
    "-e",
    "PYTHONHASHSEED=0",
    image,
    "sh",
    "-ec",
    "mkdir -p /tmp/home && exec uv run --offline --python /opt/kicad/bin/python --no-project python -B /bridge/observe.py",
  ]
  with (out / "native.log").open("xb") as f:
    return subprocess.run(cmd, timeout=420, stdout=f, stderr=subprocess.STDOUT).returncode


def run(work, out, selected, workers):
  start = monotonic()
  doc = json.loads((STUDY / "sources.json").read_bytes())
  system = environment()
  if doc["collector"] != system["study"]["collect.py"] or doc["protocol"] != system["study"]["protocol.md"]:
    raise ValueError("Invalid source authority")
  out.mkdir(exist_ok=False, parents=True)
  dump(out / "environment.json", system)
  tasks = {k: v for k, v in doc["subjects"].items() if re.fullmatch(selected, k)}
  if not tasks:
    raise ValueError("No subjects")

  def one(key):
    if not re.fullmatch("[A-Z][0-9]{2,5}", key):
      raise ValueError("Unsafe key")
    item = tasks[key]
    if item["status"] != "acquired":
      return key, {"status": "unavailable"}
    file = work / "boards" / (key + ".kicad_pcb")
    if file_hash(file) != item["seal"]:
      raise ValueError("Wrong dataset " + key)
    dest = out / key
    dest.mkdir()
    t = monotonic()
    try:
      code = launch(file, system["image"], dest)
    except subprocess.TimeoutExpired:
      code = 124
    row = dict(
      status="error",
      exit=code,
      source=item["seal"],
      wall_s=round(monotonic() - t, 4),
      files={p.name: file_hash(p) for p in dest.iterdir()},
    )
    if code == 0:
      record = json.loads((dest / "report.json").read_bytes())
      if record["reader"] != VERSION or record["source"] != file_hash(file) or record["source"] != item["seal"]:
        raise ValueError("Native readback differs")
      row["status"] = "read"
    return key, row

  results = {}
  with ThreadPoolExecutor(max_workers=workers) as pool:
    for key, result in pool.map(one, tasks):
      results[key] = result
      print(key, result["status"], result.get("exit"), result.get("wall_s"), flush=True)
  if system != environment():
    raise ValueError("Environment changed")
  dump(
    out / "readback.json",
    dict(
      sources=system["study"]["sources.json"],
      environment=file_hash(out / "environment.json"),
      wall_s=round(monotonic() - start, 4),
      selected=selected,
      items=results,
    ),
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--select", required=True, help="Full ID pattern")
  p.add_argument("--workers", type=int, choices=[1, 2], default=2)
  a = p.parse_args()
  run(a.work.resolve(), a.out.resolve(), a.select, a.workers)
