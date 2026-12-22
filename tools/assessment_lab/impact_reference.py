"""在独立的 IDBench 锁环境重建单键瞬态响应表，供 TexSys 离线使用。"""

import argparse
import copy
import hashlib
import json
from pathlib import Path

from idbench.kbd.engine import Engine
from idbench.kbd.design import Design
from idbench.kbd.protocol import Suite
from idbench.wire import read, validated

ROOT = Path(__file__).resolve().parents[2]


def signature(values):
  raw = json.dumps(values, sort_keys=True, allow_nan=False, separators=(",", ":"), ensure_ascii=False).encode()
  return "sha256:" + hashlib.sha256(raw).hexdigest()


def build(root, seed=None, count=None, rate=None):
  source = root / "examples/keyboard/pad/design.json"
  brief = read(ROOT / "examples/keyboard-matrix/src/brief.json")
  if hashlib.sha256(source.read_bytes()).hexdigest() != brief["provenance"][0]["sha256"]:
    raise ValueError("IDBench 基准设计版本不符")
  spec = brief["requirements"]
  suite = read(root / "tracks/keyboard/suites/robust.json")
  case = suite["cases"][0]
  if seed is not None:
    case["sampling"]["seed"] = seed
  if count is not None:
    case["sampling"]["n"] = count
  if rate is not None:
    case["motion"]["rate_hz"] = rate
  engine = Engine(validated(Suite, suite))
  pad = read(source)
  responses = {}
  for name, cap in spec["caps"].items():
    for switch_name, switch in spec["switches"].items():
      design = copy.deepcopy(pad)
      design["keys"] = {"k0": design["keys"]["k0"]}
      design["keys"]["k0"].update(cap=name, switch=switch_name)
      design["caps"] = {name: {k: v for k, v in cap.items() if k != "units"}}
      design["switches"] = {switch_name: {k: v for k, v in switch.items() if k not in ("min_cut_mm", "max_cut_mm")}}
      design["guides"]["plain"] = spec["guide"]
      design["shell"]["angle_deg"] = spec["angle_deg"]
      result = engine.evaluate(validated(Design, design))
      if any(r["missing"] or not r["n"] or r["status"] in ("error", "indeterminate") for r in result["rules"]):
        raise ValueError("瞬态观测不足")
      selected = {r["id"]: {k: r[k] for k in ("observed", "limit", "witness", "n", "status")}
                  for r in result["rules"]}
      if any(selected[k]["status"] != "pass" for k in ("time", "mesh")):
        raise ValueError("步长加密未收敛")
      sig = signature([cap, switch, spec["guide"], spec["angle_deg"]])
      responses[sig] = {"cap": name, "switch": switch_name, **selected}
  return dict(implementation=engine.identity, suite=engine.hash, conditions=engine.sampling_hash,
              sampling=case["sampling"], rate_hz=case["motion"]["rate_hz"], responses=responses,
              lock=hashlib.sha256((root / "uv.lock").read_bytes()).hexdigest())


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("--idbench", type=Path, required=True)
  p.add_argument("--output", type=Path, required=True)
  p.add_argument("--seed", type=int)
  p.add_argument("--count", type=int)
  p.add_argument("--rate", type=int)
  args = p.parse_args()
  table = build(args.idbench, args.seed, args.count, args.rate)
  with args.output.open("x") as out:
    json.dump(table, out, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    out.write("\n")
  for data in table["responses"].values():
    print(data["cap"], data["gap"]["observed"], data["tilt"]["observed"], data["return"]["observed"])
