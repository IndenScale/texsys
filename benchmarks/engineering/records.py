"""把受锁项目的设计、资料和目标组合成独立的数据交付任务。"""

from __future__ import annotations

import copy
from pathlib import Path

from texsys.strict_json import load

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {"aidc": "aidc-service", "keyboard": "keyboard-matrix"}


def record(name, brief, purpose, initial, solution, allowed=None, limits=None, kind="repair"):
  brief = copy.deepcopy(brief)
  brief["id"] = name
  return dict(
    format="texsys.record/1", name=name, domain=brief["domain"], kind=kind,
    instruction=purpose, brief=brief, initial=copy.deepcopy(initial),
    editable=allowed or ["/"], limits=limits or {}, solution=copy.deepcopy(solution),
    resources={"cpus": 2, "memory_mb": 1024, "agent_s": 600, "verifier_s": 60, "bytes": 524288},
  )


def load_set(domain):
  src = ROOT / "examples" / SOURCES[domain] / "src"
  return [load(src / (name + ".json")) for name in ("brief", "design", "original")]


def aidc():
  brief, reference, original = load_set("aidc")
  yield record("rack-recovery", brief,
               "Restore service after a high-density retrofit. Identify and repair the undersized electrical "
               "connection, hydraulic trunk, and backup energy chain. All rail/CDU combinations must remain operable.",
               original, reference)
  damaged = copy.deepcopy(reference)
  damaged.update(tank="T2", sink="S450", battery="B2")
  yield record("cooling-restart", brief,
               "Size the thermal store, heat sink and electrical bridge for a maintenance transfer. Retain all "
               "installed pipes and feeders. Check both the peak and the final 480 s temperature.",
               damaged, reference, ["/tank", "/sink", "/battery"], kind="retrofit")
  optimized = copy.deepcopy(reference)
  optimized["tank"] = "T5"
  for rack in optimized["racks"].values():
    rack["pipe"] = "P34"
    for path in rack["feeds"].values():
      path.update(section="C35", parallel=3)
  yield record("rack-cost", brief,
               "Reduce installed cost while retaining every service scenario. Choose actual parts and conductor "
               "counts. Cost is computed from installed route length and quantity. A cheaper infeasible plan fails.",
               reference, optimized, limits={"cost": 8105000}, kind="optimization")
  expanded = copy.deepcopy(brief)
  limits = expanded["requirements"]
  limits["racks"]["SU1-RK01"]["kw"] = 165
  limits["racks"]["SU1-RK02"]["kw"] = 205
  limits["cases"][-1]["restart_s"] = 245
  limits["assets"]["SU1-RK02"]["xy_m"] = [4.5, 2.2]
  answer = copy.deepcopy(reference)
  answer.update(sink="S900")
  yield record("unequal-racks", expanded,
               "Design the full feeder, pipe and storage specification for two unequal loads and a delayed "
               "heat sink start. No existing design is supplied. Use all requested assets at their fixed locations.",
               None, answer, kind="greenfield")


def keyboard():
  brief, reference, original = load_set("keyboard")
  wiring = copy.deepcopy(reference)
  wiring["keys"]["k0"]["diode"] = "wire"
  wiring["keys"]["k3"]["diode"] = "row-col"
  wiring["keys"]["k5"]["pins"][1] = "GP5"
  yield record("matrix-repair", brief,
               "Fix single-key detection and phantom chords without moving a switch. Keep the firmware, "
               "the plate, the switch part numbers, keycaps and cutouts. Change only diode and pin assignments.",
               wiring, reference, ["/keys/*/pins", "/keys/*/diode"])
  chassis = copy.deepcopy(reference)
  chassis["assembly"] = copy.deepcopy(original["assembly"])
  yield record("socket-jig", brief,
               "Fit a through-bolted sandwich with Kailh MX sockets. Locate every shared plate and PCB mounting "
               "hole within the owner's rectangular adjustment zones. Preserve the switch and mounting order. "
               "Set internal base depth to clear the socket stack, including tolerances. Do not move any switches.",
               chassis, reference, ["/assembly"], kind="assembly")
  original["assembly"] = copy.deepcopy(reference["assembly"])
  yield record("impact-fit", brief,
               "Select caps to prevent corner contact at every strike location and retain the existing signal "
               "path. Pay attention to stroke clearance under offset loading and to the unit budget.",
               original, reference, ["/keys/*/cap"], {"cost": 110}, "retrofit")
  firmware = copy.deepcopy(reference)
  for key in firmware["keys"].values():
    key["diode"] = "row-col"
  firmware["firmware"].update(settle_us=12, debounce_ms=2)
  firmware["firmware"]["map"]["k0"], firmware["firmware"]["map"]["k3"] = [1, 0], [0, 0]
  answer = copy.deepcopy(firmware)
  answer["firmware"] = dict(reference["firmware"], direction="row-col")
  yield record("firmware-remap", brief,
               "Commission the existing board in firmware only. Respect the installed diode orientation, "
               "restore logical actions and meet the debounce, settling and contact-to-host requirements.",
               firmware, answer, ["/firmware"], kind="commissioning")
  grid = copy.deepcopy(brief)
  grid["title"] = "九键编程盘 · 逐键装配与扫描"
  spec = grid["requirements"]
  spec.update(case_mm=[72, 74], pcb_mm=[63, 64], rollover=9)
  spec["plate"].update(center_mm=[36, 37], size_mm=[68, 70])
  spec["assembly"]["anchor_xy_mm"][2][1] = spec["assembly"]["anchor_xy_mm"][3][1] = 68
  answer = copy.deepcopy(reference)
  answer["assembly"]["holes_mm"][2][1] = answer["assembly"]["holes_mm"][3][1] = 66
  answer["firmware"]["rows"].append("GP7")
  for j, code in enumerate(["KC_END", "KC_PGDN", "KC_HOME"]):
    tag = f"k{6+j}"
    at = [17 + 19 * j, 56]
    spec["keys"][tag] = {"at_mm": at, "legend": code[3:], "code": code, "units": 1}
    grid["groups"]["keys"].append(tag)
    answer["firmware"]["map"][tag] = [2, j]
    answer["keys"][tag] = dict(reference["keys"]["k1"], xy_mm=at, pins=["GP7", f"GP{4+j}"])
  yield record("nine-key-layout", grid,
               "Design a nine-key programming pad from its fixture and key schedule. Submit all key centres, "
               "components, cutouts, contact nets, scan orientation, matrix mapping and timing.",
               None, answer, limits={"cost": 132}, kind="greenfield")


def records():
  yield from aidc()
  yield from keyboard()


def describe(item):
  return {k: v for k, v in item.items() if k != "solution"}


COMMON = """Deliver one JSON design to /work/out/design.json. The complete public brief and initial design are
in /work/public/record.json. The editable paths use / for the whole design and * for one existing object ID.
All other fields remain fixed. Preserve the requested objects. Extra calculated values, unlisted models, missing
data or infeasible hard constraints cannot earn a reward. All conditions and all limits in record.json apply.

Run `sh /work/public/check.sh` to review your candidate offline. The verifier evaluates a fresh copy of the
design separately. Only this JSON file is submitted. No tools or generated reports are accepted in place of it.
"""

FORMATS = {
  "aidc": """Design object fields are racks, header, tank, sink, battery. The last four are IDs from the pipes,
tanks, sinks and batteries tables. Each required rack ID maps to a record with a feeds object keyed by rail
ID, pairs (number of supply/return pairs), and pipe (pipe ID). A feed contains section (cable ID) and
parallel (an integer per rail). One rail and one CDU are active at a time. The sole rail must carry the
entire load, including auxiliaries. Effective storage is limited by the chosen tank. Calculate required
flow from liquid heat and delta T. Keep the hot lane under its flow and velocity limits. Sink restart
begins after bridge_s + restart_s, then ramps to capacity. Equipment prices and dimensions are in the brief.
""",
  "keyboard": """Design object fields are plate, keys, firmware, assembly. Plate contains material and thickness_mm.
Assembly contains holes_mm (an ordered list of four [x,y] mounting hole centres, indexed by anchor_xy_mm)
and floor_depth_mm (from plate top to the case inner floor). Plate and PCB share a centre. The hole edge
margin must include hole, centre, and edge tolerances. Adjust each anchor by at most zone_mm per axis.
The socket depth includes the PCB, measured from the PCB upper face below the plate gap.
Each requested key maps to xy_mm (two numbers), switch, cap, cut_mm (square side), pins (row GPIO then
column GPIO) and diode (col-row, row-col, wire or open). Firmware contains rows and cols (ordered pin
arrays), direction (col-row or row-col, indicating current direction), map (required key ID to a zero-based
[row index, column index] pair), settle_us and debounce_ms (integers). Contacts must produce the correct
events independently and together. Robust contact checks include 2.5 N offset strikes. Price is per item.
""",
}


def instruction(item):
  return "\n\n".join(("# " + item["name"], item["instruction"], COMMON.strip(), FORMATS[item["domain"]].strip())) + "\n"
