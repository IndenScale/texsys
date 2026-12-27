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


def differential(recipe, duty):
  """Use the same SDL topology for one transmitter in place of two gauges per train."""
  rule = next(r for r in recipe["instances"] if r["component"] == "Pump")
  specs = rule["objects"]
  for name in ["PI-{id}A", "PI-{id}B"]:
    del specs[name]
  tag = "PDT-{id}"
  pump = duty == "pump"
  label = "泵升压" if pump else "过滤器压降"
  specs[tag] = {"kind": "PDT", "name": label, "detail": "正向差压", "schedule": False, "basis": "?"}
  a, b, c = ["YS-{id}", "{id}", "NR-{id}"] if pump else ["HV-{id}A", "YS-{id}", "{id}"]
  rule["sheets"]["PID-01"]["taps"] = [[a, b, tag], [b, c, tag]]
  sheet = next(s for s in recipe["sheets"] if s["id"] == "PID-01")
  sheet["title"] = "泵组与" + label + "测量"
  sheet["subtitle"] = "公用工程   /   双引压差压变送器"
  sheet["caption"] = (
    "泵出口接 H，入口接 L。" if pump else "过滤器入口接 H，出口接 L。"
  ) + "每支路一台差压变送器。引压附件、量程及信号去向待定。"
  return recipe


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--pumps", type=int, choices=range(1, 9), default=8)
  parser.add_argument("--differential", choices=["pump", "filter"], help="Show one differential transmitter per train")
  args = parser.parse_args()
  count = args.pumps
  with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp).resolve()
    (d / "src").mkdir()
    shutil.copytree(BASE / "assets", d / "assets")
    if args.differential:
      recipe = d / "assets/book.json"
      recipe.write_text(
        json.dumps(differential(json.loads(recipe.read_text()), args.differential), ensure_ascii=False, indent=2) + "\n"
      )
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
    suffix = "-" + args.differential if args.differential else ""
    target = BASE / "build" / f"station-{count}{suffix}"
    shutil.copytree(out, target, dirs_exist_ok=True)
    print(target / "plant.pdf")


if __name__ == "__main__":
  main()
