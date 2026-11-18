"""Measure desktop file reads, project state and USD scenes over local sidecar IPC."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import time

from studio_probe import studio_probe


def measure(operation, repeat):
  samples = []
  for _ in range(repeat):
    started = time.perf_counter()
    result = operation()
    samples.append(round((time.perf_counter() - started) * 1000, 3))
  return result, {"samples_ms": samples, "median_ms": round(statistics.median(samples), 3),
                  "p95_ms": sorted(samples)[math.ceil(len(samples) * 0.95) - 1],
                  "max_ms": max(samples)}


def benchmark(request, root, paths, scenes, repeat, *, scene_geometry=False):
  def read(method, query):
    data = request(root, method, query=query)
    return data, len(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode())

  def run(route, query, count):
    (data, size), timings = measure(lambda: read(route, query), count)
    return data, {"bytes": size, "status": data.get("status"), **timings}

  files = []
  for path in paths:
    query = {"path": path}
    first, opening = run("files.read", query, 1)
    _, warm = run("files.read", query, repeat)
    _, unchanged = run("files.read", {**query, "revision": first["poll_revision"]}, repeat)
    files.append({"path": path, "first": opening, "warm": warm, "conditional": unchanged})
  scene_results = []
  for path in scenes:
    document, opening = run("files.read", {"path": path}, 1)
    query = {"path": path, "version": document["version"]}
    if scene_geometry:
      query["view"] = "geometry"
    scene, initial = run("domain.scene", query, 1)
    _, unchanged = run("domain.scene", {**query, "revision": scene["revision"]}, repeat)
    scene_results.append({"path": path, "objects": len(scene["objects"]), "view": query.get("view", "full"), "file": opening,
                          "first": initial, "conditional": unchanged})
  state, state_first = run("domain.state", {"summary": "1"}, 1)
  _, state_unchanged = run("domain.state", {"summary": "1", "revision": state["poll_revision"]}, repeat)
  _, listing = run("files.list", {"compact": "1"}, 1)
  return {"scope": "Desktop Node handlers and Python domain IPC, including local JSON transport.",
          "project": state["project"]["path"], "files": files, "scenes": scene_results,
          "state": {"first": state_first, "conditional": state_unchanged}, "listing": listing}


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("-p", "--project", type=Path, default=Path("examples/hvac-dynamic-station"))
  parser.add_argument("--file", action="append", dest="files", help="Project-relative file; repeat for multiple files.")
  parser.add_argument("--scene", action="append", default=[], help="Project-relative USD path; repeat for multiple scenes.")
  parser.add_argument("--scene-geometry", action="store_true", help="Measure the geometry response used by Studio's USD viewport.")
  parser.add_argument("--repeat", type=int, default=5)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  if args.repeat < 1:
    parser.error("--repeat must be positive.")
  root = args.project.resolve()
  paths = args.files or ["texsys.toml", "src/system.sdl.json", "build/drawings/schematics/system-check.json",
                         "build/drawings/schematics/system.html", "build/drawings/schematics/system.json"]
  repo = Path(__file__).resolve().parents[1]
  revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
  dirty = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
  report = {"created_at": datetime.now(timezone.utc).isoformat(), "revision": revision,
            "working_tree_dirty": bool(dirty), "project": str(root), "platform": platform.platform(),
            "python": platform.python_version(), "repeat": args.repeat}
  with studio_probe() as request:
    report.update(benchmark(request, root, paths, args.scene, args.repeat, scene_geometry=args.scene_geometry))
  args.output.parent.mkdir(parents=True, exist_ok=True)
  args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
  main()
