"""从受锁的研究项目独立复核馈线潮流、压差表、储热、故障工况和键盘扫描。"""

from __future__ import annotations

import argparse
from collections import Counter
import copy
import itertools
import json
import math
from pathlib import Path
import sys
import subprocess

from texsys.assessment import Review, assess, scope
from texsys.evidence import canonical_json_digest, file_digest
from texsys.package_runtime import load_project_provider
from texsys.strict_json import load

ROOT = Path(__file__).resolve().parents[2]


def check_power():
  import numpy as np
  import pandapower as pp
  from scipy.optimize import brentq
  import scipy

  project = ROOT / "examples/aidc-service"
  report = assess(project)
  from texsys_aidc_service.physics import feed, pressure, ride_through

  def unique_meter(data, group):
    return [v for v in data.values() for v in v[group].values() if v is not None]

  spec = load(project / "src/brief.json")["requirements"]
  lines = [(rq["kw"], result["resistance"], result["parallel"])
           for sc in report["facts"]["scenarios"].values()
           for tag, result in sc["power"].items() for rq in [spec["racks"][tag]]]
  # Not used to choose the project feeder or the limits.
  lines.extend(itertools.product((80, 183, 260), (0.0018, 0.012, 0.06), (1, 3, 4)))
  net = pp.create_empty_network(sn_mva=1)
  ref = pp.create_bus(net, vn_kv=0.48)
  pp.create_ext_grid(net, ref, vm_pu=1.0)
  data = []
  for power, resistance, n in lines:
    bus = pp.create_bus(net, vn_kv=0.48)
    pp.create_line_from_parameters(net, ref, bus, length_km=1, r_ohm_per_km=resistance,
                                   x_ohm_per_km=0, c_nf_per_km=0, max_i_ka=0.124, parallel=n)
    pp.create_load(net, bus, p_mw=power / 1000, q_mvar=power / 1000 * math.sqrt(1 / 0.98**2 - 1))
    data.append(feed(power, 480, 0.98, resistance, n))
  pp.runpp(net, algorithm="nr", numba=False, calculate_voltage_angles=False, tolerance_mva=1e-11)
  if not net.converged:
    raise ArithmeticError("Independent load flow did not converge.")
  voltage = max(abs(np.array([d["v"] for d in data]) - net.res_bus.vm_pu.to_numpy()[1:] * 480))
  current = max(abs(np.array([d["amperes"] for d in data])
                    - net.res_line.i_ka.to_numpy() * 1000 / np.array([d["parallel"] for d in data])))
  loss = max(abs(net.res_line.pl_mw.to_numpy() * 1000 - np.array([d["loss_kw"] for d in data])))
  heads = []
  for trial in unique_meter(report["facts"]["scenarios"], "water"):
    for item in ("header", "branch"):
      r = trial[item]
      water = spec["water"]
      rel = water["roughness_mm"] / 1000 / r["diameter_m"]
      f = brentq(lambda f: 1/math.sqrt(f) + 2*math.log10(rel/3.7 + 2.51/(r["reynolds"]*math.sqrt(f))), .005, .2)
      heads.append(abs(f - r["factor"]))
  for lpm, pipe in itertools.product((2, 5, 70, 130, 240), spec["pipes"].values()):
    r = pressure(lpm, pipe, 11.2, spec["water"])
    if r and r["reynolds"] < 2300:
      q = lpm / 60000
      exact_pa = 128 * spec["water"]["viscosity_pa_s"] * 11.2 * q / (math.pi * r["diameter_m"]**4)
      minor = pipe["k"] * spec["water"]["density_kg_m3"] * r["velocity"]**2 / 2
      if abs(r["kpa"] * 1000 - minor - exact_pa) > 1e-8:
        raise ArithmeticError("Laminar pressure mismatch.")
  curves = []
  for name, sc in report["facts"]["scenarios"].items():
    condition = sc["condition"]
    history = sc["transient"]
    q = history["heat_kw"]
    for restart, duty, ramp in itertools.product(
      (condition["bridge_s"] + condition["restart_s"], 159.125, 488.3), (history["rejection_kw"], 320.0), (30.0, 57.4)
    ):
      a = ride_through(q, duty, history["capacity_kj_k"], condition["start_c"], restart, ramp, spec["window_s"])
      differences = []
      for dt in (.5, .05):
        t = np.arange(1, round(spec["window_s"] / dt) + 1) * dt
        cooled = duty * np.clip((t - dt / 2 - restart) / ramp, 0, 1)
        energy = np.cumsum((q - cooled) * dt)
        temp = condition["start_c"] + np.maximum(0, energy) / history["capacity_kj_k"]
        differences.append(max(abs(float(np.max(temp)) - a["peak_c"]), abs(float(temp[-1]) - a["final_c"])))
      curves.append(dict(case=name, delay=restart, duty=duty, ramp=ramp, errors=differences))
  max_error = [max(c["errors"][i] for c in curves) for i in range(2)]
  passed = voltage < 1e-6 and current < 1e-6 and loss < 1e-6 and max(heads) < 1e-10 and max_error[1] < 1e-6
  return dict(status="pass" if passed else "fail", tools={"pandapower": pp.__version__, "scipy": scipy.__version__},
              basis=report["input_digest"], loadflows=len(lines), max_voltage_v=float(voltage),
              max_current_a=float(current), max_loss_kw=float(loss), friction_count=len(heads),
              max_factor_error=max(heads), thermal_count=len(curves), time_steps_s=[.5, .05],
              max_temperature_error_k=max_error, thermal=curves)


def signals(keys, pressed, outputs, cells, direction):
  """Independent electrical reference: drive each output low, relax contact states to a fixed point."""
  result = set()
  for out in outputs:
    low = {out}
    previous = 0
    while len(low) != previous:
      previous = len(low)
      for label in pressed:
        row, col = keys[label]["pins"]
        kind = keys[label]["diode"]
        if row in low and kind in ("wire", "col-row"):
          low.add(col)
        if col in low and kind in ("wire", "row-col"):
          low.add(row)
    for pin in low:
      cell = (out, pin) if direction == "col-row" else (pin, out)
      if cell in cells:
        result.add(cells[cell])
  return result


def check_keyboard():
  project = ROOT / "examples/keyboard-matrix"
  report = assess(project)
  from texsys_keyboard.matrix import scan

  brief = load(project / "src/brief.json")
  spec = brief["requirements"]
  design = load(project / "src/design.json")
  firmware, keys = design["firmware"], design["keys"]
  cells = {tuple(k["pins"]): name for name, k in keys.items()}
  subsets = [s for n in range(len(keys)+1) for s in itertools.combinations(keys, n)]
  expected = scope(brief)
  counts = Counter()
  examples = []
  for direction in ("col-row", "row-col"):
    firmware["direction"] = direction
    outputs = firmware["rows" if direction == "col-row" else "cols"]
    for diodes in itertools.product(("col-row", "row-col", "open", "wire"), repeat=len(keys)):
      for key, state in zip(keys.values(), diodes, strict=True):
        key["diode"] = state
      review = Review(expected)
      scan(keys, firmware, spec, review)
      first, missing = {}, set()
      for pressed in subsets:
        sensed = signals(keys, pressed, outputs, cells, direction)
        if len(pressed) == 1:
          missing.update(set(pressed) - sensed)
        for target in sensed.difference(pressed):
          first.setdefault(target, len(pressed))
      predicted = {k: len(v) for k, v in review.facts["scan"]["ghosts"].items()}
      unreadable = {label for (rule, label, _), value in review.entries.items()
                    if rule == "K-READ" and value["status"] != "pass"}
      counts["wirings"] += 1
      counts["pressed_sets"] += len(subsets)
      truth = not missing and not first
      output = not predicted and not unreadable
      counts["positive" if truth else "negative"] += 1
      counts["false_accept"] += int(output and not truth)
      counts["false_reject"] += int(not output and truth)
      if first != predicted or missing != unreadable:
        counts["mismatch"] += 1
        if len(examples) < 5:
          examples.append(dict(direction=direction, diodes=diodes, expected=first, found=predicted))
  return dict(status="fail" if counts["mismatch"] else "pass", basis=report["input_digest"],
              counters=dict(counts), disagreements=examples)


def check_transfer(folder):
  project = ROOT / "examples/keyboard-matrix"
  load_project_provider(project, "texsys.assessment", "keyboard")
  from texsys_keyboard.matrix import scan

  results = []
  brief = load(project / "src/brief.json")
  brief["criteria"] = {k: v for k, v in brief["criteria"].items() if k in (
    "K-READ", "K-GHOST", "K-DELAY", "K-SETTLE", "K-BOUNCE")}
  for product in ("keychron-q1-max", "keychron-q2-max", "keychron-q6-max"):
    source = folder / "tracks/keyboard/products" / product
    doc, audit = load(source / "design.json"), load(source / "evidence.json")
    count_r, count_c = doc["pcb"]["matrix"]
    rows = [f"R{i}" for i in range(count_r)]
    cols = [f"C{j}" for j in range(count_c)]
    cells = {tag: item["matrix"] for tag, item in doc["keys"].items()}
    brief["groups"]["keys"] = list(cells)
    spec = copy.deepcopy(brief["requirements"])
    spec.update(available_pins=rows + cols, keys={key: {"code": key} for key in cells}, rollover=len(cells))
    keys = {tag: dict(pins=[rows[i], cols[j]], diode="col-row") for tag, (i, j) in cells.items()}
    fw = dict(rows=rows, cols=cols, direction="col-row", map=cells, debounce_ms=5, settle_us=25)
    trial = []
    for tag in [None, *sorted(keys)]:
      if tag is not None:
        keys[tag]["diode"] = "wire"
      review = Review(scope(brief))
      scan(keys, fw, spec, review)
      found = review.facts["scan"]["ghosts"]
      trial.append({"bridged": tag, "ghosts": len(found), "first": next(iter(found.items()), None)})
      if tag is not None:
        keys[tag]["diode"] = "col-row"
    affected = sum(bool(i["ghosts"]) for i in trial[1:])
    results.append(dict(product=product, keys=len(cells), matrix=[count_r, count_c], firmware=audit["firmware"],
                        source=file_digest(source / "design.json"), baseline=trial[0]["ghosts"], affected=affected,
                        candidates=trial[1:]))
  return dict(status="pass" if all(not r["baseline"] and r["affected"] for r in results) else "fail", products=results)


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  parser.add_argument("--idbench", type=Path)
  parser.add_argument("--domain", choices=["aidc", "keyboard", "transfer"])
  args = parser.parse_args()
  if not args.domain:
    # A different project graph must be loaded in a fresh interpreter.
    for name in ("aidc", "keyboard", "transfer"):
      if name == "transfer" and not args.idbench:
        continue
      subprocess.run(["uv", "run", "--locked", str(Path(__file__).resolve()), "--output", str(args.output),
                      "--domain", name, *(["--idbench", str(args.idbench)] if args.idbench else [])], check=True)
    sys.exit()
  outcome = {"aidc": check_power, "keyboard": check_keyboard, "transfer": lambda: check_transfer(args.idbench)}[args.domain]()
  report = {**outcome, "program": file_digest(Path(__file__)), "environment": file_digest(ROOT / "uv.lock")}
  args.output.mkdir(exist_ok=True, parents=True)
  with (args.output / (args.domain + ".json")).open("x") as f:
    json.dump(report, f, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)
    f.write("\n")
  print(args.domain, report["status"], canonical_json_digest(report))
  sys.exit(int(report["status"] != "pass"))
