"""Measure locked builds of the hybrid data center and named target resolution."""

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from texsys.dependencies import lock_project
from texsys.evidence import canonical_digest
from texsys.execution import build_project
from texsys.targets import TargetDefinition, TargetResult, resolve_targets


def measure(operation, repeat, verify=None):
  times = []
  for _ in range(repeat):
    start = perf_counter()
    result = operation()
    times.append(round((perf_counter() - start) * 1000, 3))
    if verify:
      verify(result)
  return result, {"median_ms": median(times), "samples_ms": times}


def benchmark(root, repeat, count):
  def identity(report):
    return canonical_digest({
      "inputs": report["input_digest"],
      "targets": [(t["id"], t["status"]) for t in report["targets"]],
      "artifacts": [(a["path"], a["digest"], a["complete"], a["published"]) for a in report["artifacts"]],
    })

  first, cold = measure(lambda: build_project(root), 1)
  reference = json.loads(first.report.read_text())
  if first.status != "pass" or not reference["targets"]:
    raise RuntimeError("Expected a successful initial build with targets.")
  expected = identity(reference)

  def verify_cached(result):
    report = json.loads(result.report.read_text())
    if result.status != "pass" or identity(report) != expected or any(
      t["execution"] != "cached" for t in report["targets"]
    ):
      raise RuntimeError("The repeat build did not fully reuse the same verified outputs.")

  _, cached = measure(lambda: build_project(root), repeat, verify_cached)
  locked, verification = measure(lambda: lock_project(root, check=True), repeat)
  entries = {f"plan-{i}": {"using": "plan", "output": f"build/drawings/{i}.svg"} for i in range(count)}
  manifest = {"build": {"default_targets": list(entries), "targets": entries}}

  class Plans:
    def targets(self):
      return (TargetDefinition("plan", "bench", "1", lambda ctx: TargetResult(), named_output=True),)

  selection, resolution = measure(lambda: resolve_targets((Plans(),), manifest), repeat)
  return {
    "python": platform.python_version(), "platform": platform.platform(),
    "TEXSYS_BUILD_JOBS": os.environ.get("TEXSYS_BUILD_JOBS", "auto"),
    "input_digest": reference["input_digest"], "toolchain_digest": reference["toolchain_digest"],
    "result_digest": expected, "targets": len(first.targets), "artifacts": len(reference["artifacts"]),
    "cold_build": cold, "cached_build": cached,
    "lock_check": {"packages": len(locked.packages), **verification},
    "resolve": {"named_targets": len(selection.resolved), **resolution},
  }


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--repeat", type=int, default=5)
  parser.add_argument("--named", type=int, default=500)
  args = parser.parse_args()
  if args.repeat < 1 or args.named < 1:
    parser.error("--repeat and --named must be positive.")
  example = Path(__file__).resolve().parents[1] / "examples/datacenter-hybrid-unit"
  # Keep relative paths in the lock intact without touching the example's build history.
  with TemporaryDirectory(dir=example.parent) as tmp:
    shutil.copytree(example, tmp, dirs_exist_ok=True, ignore=shutil.ignore_patterns("build"), symlinks=True)
    print(json.dumps(benchmark(Path(tmp), args.repeat, args.named), indent=2))
