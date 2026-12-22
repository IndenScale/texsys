"""重算本排三维空气启动试验，或从原始场和逐步日志离线复核。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile
import sys
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, write_json
from texsys.status import status_exit_code

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import verify_aidc_row as row  # noqa: E402
from tools.row_air_case import SOLVER, TRIALS, write_deck  # noqa: E402
from tools.row_air_reference import check, review  # noqa: E402

COMMAND = (
  "set -e; blockMesh >log.mesh 2>&1; checkMesh >log.check 2>&1; "
  "postProcess -func writeCellVolumes -time 0 >log.volume 2>&1; "
  "postProcess -func writeCellCentres -time 0 >log.centre 2>&1; "
  f"{SOLVER} >log.solver 2>&1"
)


def bind(project, evidence):
  """全量重算九个方案后才接受联合方案的载荷。禁止拼接另一轮报告。"""
  with TemporaryDirectory() as tmp:
    root = Path(tmp)
    report = row.generate(project, root)
    check(row._files(root) == row._files(evidence), "row replay mismatch")
    plan = json.loads((root / "joint/air-input.json").read_text())
    joint = report["cases"]["joint"]
    check(joint["bounds"]["status"] == joint["gates"]["screen"] == "pass", "joint inputs not feasible for air trial")
    check(
      plan["design_digest"] == joint["design_digest"] and plan["source_digest"] == report["input_digest"],
      "unbound row design",
    )
    from texsys_hvac.airflow_cfd_openfoam import OPENFOAM_IMAGE

    check(re.fullmatch("docker.io/microfluidica/openfoam@sha256:[0-9a-f]{64}", OPENFOAM_IMAGE), "image not locked")
    return {
      "plan": plan,
      "row_digest": canonical_digest(report),
      "image": OPENFOAM_IMAGE,
      "command": COMMAND,
      "joint_status": joint["status"],
    }


def launch(folder, image):
  # Preserve the raw boundary records losslessly without thousands of loose files.
  with TemporaryDirectory(dir=folder.parent) as tmp:
    work = Path(tmp) / "case"
    shutil.copytree(folder, work)
    try:
      solve(work, image)
      with ZipFile(folder / "return-faces.zip", "x", compression=ZIP_DEFLATED) as archive:
        for field in ("mixed", "flow"):
          for path in sorted((work / "postProcessing" / field / "surface").glob("*/*.raw")):
            archive.write(path, path.relative_to(work / "postProcessing").as_posix())
      for path in work.rglob("*"):
        relative = path.relative_to(work)
        if not path.is_file() or "surface" in relative.parts:
          continue
        target = folder / relative
        if target.exists():
          check(target.read_bytes() == path.read_bytes(), "solver changed input " + str(relative))
        else:
          target.parent.mkdir(exist_ok=True, parents=True)
          shutil.copyfile(path, target)
    except Exception:
      for path in work.glob("log.*"):
        shutil.copyfile(path, folder / path.name)
      raise


def solve(folder, image):
  args = [
    "podman",
    "run",
    "--rm",
    "--pull=never",
    "--network=none",
    "-v",
    f"{folder}:/case",
    "-w",
    "/case",
    image,
    "bash",
    "-lc",
    COMMAND,
  ]
  result = subprocess.run(args, timeout=1500, capture_output=True, text=True, check=False)
  if result.returncode:
    raise RuntimeError(f"{folder.name}: solver exit {result.returncode}, see log.* {result.stderr[-500:]}")


def check_decks(folder, plan):
  with TemporaryDirectory() as tmp:
    root = Path(tmp)
    for trial in TRIALS:
      write_deck(root / trial, plan, trial)
    expected = row._files(root)
    actual = row._files(folder)
    check(all(actual.get(k) == digest for k, digest in expected.items()), "changed solver deck")
    return canonical_digest(expected)


def run(project, evidence, folder, verify):
  bound = bind(project, evidence)
  plan = bound["plan"]
  if verify:
    files = row._files(folder)
    record = json.loads((folder / "report.json").read_text())
    files.pop("report.json")
    check(record["files"] == files, "changed or missing CFD artifact")
    check(json.loads((folder / "input.json").read_text()) == bound, "different row, driver or image")
  else:
    folder.mkdir(parents=True, exist_ok=False)
    write_json(folder / "input.json", bound)
    for name in TRIALS:
      write_deck(folder / name, plan, name)
    with ThreadPoolExecutor(max_workers=3) as pool:
      list(
        pool.map(
          lambda name: launch(folder / name, bound["image"]),
          ("fine", "four-corrections", "short-step", "medium", "long-step", "cold-return", "coarse"),
        )
      )
    files = row._files(folder)
  deck = check_decks(folder, plan)
  result = review(folder, plan)
  check(row._inputs(project) == json.loads((evidence / "report.json").read_text())["inputs"], "changed row source")
  check(
    bound["row_digest"] == canonical_digest(json.loads((evidence / "report.json").read_text())), "changed row report"
  )
  current = row._files(folder)
  if verify:
    current.pop("report.json")
  check(
    current == files and json.loads((folder / "input.json").read_text()) == bound, "air evidence changed during review"
  )
  check(
    row._files(evidence)
    == (
      json.loads((evidence / "report.json").read_text())["files"]
      | {"report.json": row.file_digest(evidence / "report.json")}
    ),
    "row files changed",
  )
  row.locked_package_roots(project)
  report = {
    **result,
    "schema_version": 1,
    "kind": "texsys.row.air-trial-review",
    "files": files,
    "deck_digest": deck,
    "input_digest": canonical_digest(bound),
    "row_digest": bound["row_digest"],
    "design_digest": plan["design_digest"],
    "image": bound["image"],
    "joint_status": bound["joint_status"],
  }
  if verify:
    check(report == record, "air review differs from raw results")
  else:
    write_json(folder / "report.json", report)
  return report


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--project", type=Path, default=row.DEFAULT)
  parser.add_argument("--row", type=Path, required=True)
  target = parser.add_mutually_exclusive_group(required=True)
  target.add_argument("--output", type=Path)
  target.add_argument("--verify", type=Path)
  args = parser.parse_args()
  try:
    report = run(args.project.resolve(), args.row.resolve(), (args.verify or args.output).resolve(), bool(args.verify))
    print(
      json.dumps(
        {k: report[k] for k in ("status", "joint_status", "input_digest", "checks", "engineering_release")}
        | {"replay": "identical" if args.verify else "created"},
        ensure_ascii=False,
      )
    )
    return status_exit_code(report["status"])
  except (KeyError, FileNotFoundError, ValueError) as exc:
    print(json.dumps({"status": "indeterminate", "reason": str(exc), "engineering_release": False}))
    return 3
  except Exception as exc:
    print(json.dumps({"status": "error", "reason": f"{type(exc).__name__}: {exc}", "engineering_release": False}))
    return 2


if __name__ == "__main__":
  raise SystemExit(main())
