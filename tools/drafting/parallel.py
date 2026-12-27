"""Grow the station by cloning only the SDL pump and its port connections."""

from pathlib import Path
import argparse
import json
import shutil
import subprocess
import sys
import tempfile

from print_book import plot

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "examples/plant-drafting"


def resized(source, count):
  doc = json.loads(source.read_text())
  station = doc["components"][doc["root"]]
  unit = station["instances"]["P1"]
  links = [edge for edge in station["connections"] if any(edge[k].startswith("P1.") for k in ("from", "to"))]
  station["connections"] = []
  station["instances"] = {k: v for k, v in station["instances"].items() if v["component"] != unit["component"]}
  for i in range(1, count + 1):
    station["instances"][f"P{i}"] = unit
    for edge in links:
      new = {k: edge[k].replace("P1.", f"P{i}.") for k in ("from", "to")}
      new["id"] = edge["id"][:-1] + str(i)
      station["connections"].append(new)
  return doc


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--pumps", type=int, choices=range(1, 9), default=8)
  count = parser.parse_args().pumps
  with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp).resolve()
    (d / "src").mkdir()
    shutil.copytree(BASE / "assets", d / "assets")
    manifest = (BASE / "texsys.toml").read_text().replace("../../packages/", str(ROOT / "packages") + "/")
    (d / "texsys.toml").write_text(manifest)
    path = Path("src/system.sdl.json")
    (d / path).write_text(json.dumps(resized(BASE / path, count), indent=2) + "\n")
    for verb in ("lock", "build"):
      subprocess.run([sys.executable, "-m", "texsys", verb, "-p", str(d)], check=True)
    out = d / "build/plant"
    document = json.loads((out / "drawing.json").read_text())
    if len(document["source"]["sheets"][-1]["tags"]) != count:
      raise ValueError("missing unit")
    (out / "plant.pdf").write_bytes(plot(document))
    target = BASE / "build" / f"station-{count}"
    shutil.copytree(out, target, dirs_exist_ok=True)
    print(target / "plant.pdf")


if __name__ == "__main__":
  main()
