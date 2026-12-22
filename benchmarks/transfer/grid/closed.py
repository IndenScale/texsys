"""Re-evaluate the packaged controls with the standard-library runtime, from outside the development environment."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
from tempfile import TemporaryDirectory

from census import ROOT, HERE, require, dossier, load, file_sha, write, encode


def run(case):
  task, expected = case
  root = task / "tests"
  raw = task / "environment/public"
  require(
    load(root / "contract.json") == load(raw / "contract.json")
    and file_sha(root / "score.py") == file_sha(raw / "score.py"),
    "Different judge",
  )
  positive = load(task / "solution/design.json")
  invalid = load(raw / "record.json")["initial"]
  require(not {"solution", "answer", "reference"} & load(raw / "record.json").keys(), "Leak")
  probes = {
    "reference": positive,
    "absent": None,
    "initial": invalid,
    "invalid": [],
    "forged": dict(positive, status="pass"),
  }
  counts = Counter()
  with TemporaryDirectory() as tmp:
    work = Path(tmp)
    for role, doc in probes.items():
      folder = raw if role == "invalid" else root
      path = work / (role + ".json")
      if doc is not None:
        path.write_bytes(encode(doc))
      logs = work / role
      cmd = [
        "uv",
        "run",
        "--locked",
        "--offline",
        "--project",
        str(ROOT / "benchmarks/engineering/runtime"),
        "python",
        "-B",
        str(folder / "score.py"),
        "--candidate",
        str(path),
        "--logs",
        str(logs),
      ]
      env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_RUN_RECURSION_DEPTH", "PYTHONPATH", "PYTHONHOME"}
      }
      env.update(PYTHONPATH=str(folder / "src"), PYTHONDONTWRITEBYTECODE="1")
      result = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=50)
      require(result.returncode == 0, result.stderr[-300:])
      report = load(logs / "checks.json")
      want = expected["controls"][role]
      require(
        int((logs / "reward.txt").read_text()) == report["reward"] == int(role == "reference"), "Wrong acceptance"
      )
      require(all(report[k] == v for k, v in want.items()), "Control drift")
      counts[report["status"]] += 1
  return task.name, dict(counts)


def test(source, pin, out):
  folder = dossier.trusted(source, pin)
  tasks = []
  for group in sorted((folder / "harbor").iterdir()) if (folder / "harbor").exists() else []:
    cases = load(group / "qa.json")["results"]
    tasks.extend((group / "tasks" / name, expected) for name, expected in cases.items())
  require(len(tasks) == load(folder / "summary.json")["classes"], "Incomplete set")
  with ThreadPoolExecutor(max_workers=3) as pool:
    result = dict(pool.map(run, tasks))
  counts = sum((Counter(v) for v in result.values()), Counter())
  require(len(result) == len(tasks) and sum(counts.values()) == 5 * len(tasks), "Missing task")
  dossier.trusted(source, pin)
  write(
    out,
    dict(classes=len(tasks), content=pin, program=file_sha(HERE / "closed.py"), results=result, counts=dict(counts)),
  )
  print(len(tasks), dict(counts))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("run", type=Path)
  p.add_argument("pin")
  p.add_argument("out", type=Path)
  a = p.parse_args()
  test(a.run.resolve(), a.pin, a.out.resolve())
