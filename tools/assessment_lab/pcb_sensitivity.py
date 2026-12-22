"""在 IDBench 自己的锁环境中评估省略 PCB 对同一六键盘工程指标的影响。"""

import argparse
from copy import deepcopy
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path

from idbench.kbd.design import Design
from idbench.kbd.engine import Engine
from idbench.kbd.protocol import Suite
from idbench.wire import read, validated


def digest(file):
  return sha256(file.read_bytes()).hexdigest()


def measure(root, output):
  design_file = root / "examples/keyboard/pad/design.json"
  reference = read(design_file)
  suite_file = root / "tracks/keyboard/suites/coupled.json"
  base = read(suite_file)
  cases = []
  for step, board_step in ((4, 6), (3, 4), (2, 3)):
    for assembly, thickness, coupling in [
      ("plate", 1.6, 12), ("plate-pcb", 1.6, 12), ("plate-pcb", 1.2, 12), ("plate-pcb", 2.0, 12),
      ("plate-pcb", 1.6, 3), ("plate-pcb", 1.6, 48),
    ]:
      study = deepcopy(base)
      sample = deepcopy(reference)
      cfg = study["cases"][0]
      cfg["structure"].update(assembly=assembly, step_mm=step, pcb_step_mm=board_step)
      if assembly == "plate":
        cfg["structure"].pop("pcb_step_mm")
      sample["pcb"].update(thickness_mm=thickness, coupling_N_mm=coupling)
      # Same supports, components, low-amplitude excitation and material for every paired comparison.
      engine = Engine(validated(Suite, study))
      result = engine.evaluate(validated(Design, sample))
      readings = {}
      for row in result["rules"]:
        if row["missing"] or not row["n"] or row["status"] in ("error", "indeterminate"):
          raise ValueError((assembly, row))
        readings[row["id"]] = {k: row[k] for k in ("observed", "unit", "n", "status", "witness")}
      cases.append(dict(assembly=assembly, pcb_mm=thickness if assembly=="plate-pcb" else None,
                        coupling_n_mm=coupling if assembly=="plate-pcb" else None,
                        plate_step_mm=step, pcb_step_mm=board_step if assembly=="plate-pcb" else None,
                        readings=readings, suite=engine.hash, sample=result["design_sha256"], implementation=engine.identity))
      print(assembly, step, thickness, coupling, {k: v["observed"] for k, v in readings.items()}, flush=True)
  comparison = []
  for step in (4, 3, 2):
    single, joint = [x for x in cases if x["plate_step_mm"] == step][:2]
    delta = {name: 100*(joint["readings"][name]["observed"]/single["readings"][name]["observed"]-1)
             for name in ("stiff", "first", "acceleration", "amplitude")}
    comparison.append({"plate_step_mm": step, "joined_vs_plate_pct": delta})
  report = {"format": "texsys.pcb-sensitivity/1", "reference": digest(design_file), "suite": digest(suite_file),
            "lock": digest(root / "uv.lock"), "program": digest(Path(__file__)),
            "numpy": version("numpy"), "scipy": version("scipy"), "conditions": base["cases"][0],
            "observations": cases, "comparison": comparison}
  with output.open("x") as stream:
    json.dump(report, stream, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
    stream.write("\n")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--idbench", type=Path, required=True)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  measure(args.idbench, args.output)
