"""Public calculation sheets. Verdict and proof data are intentionally outside the display payload."""

from __future__ import annotations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
sys.path[:0] = [str(ENGINE / d) for d in ("crossviews", "architecture", "power_runs")]
import indexed  # noqa:E402
import corridors  # noqa:E402
import electric  # noqa:E402
from power_paths import check, fingerprint, file_sha  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

DRIVERS = {d.SCOPE["family"]: d for d in (indexed, corridors, electric)}
RELATION = {
  "unique_response": "=",
  "cycle_budget": "<=",
  "inventory_count": "=",
  "retained_after_loss": ">=",
  "area_um2": "<=",
  "load_g_m": "<=",
}
UNITS = {
  "unique_response": "signatures",
  "cycle_budget": "cycles",
  "inventory_count": "cables",
  "retained_after_loss": "cables",
  "area_um2": "um2",
  "load_g_m": "g/m",
  "periodic": "register",
  "instantaneous": "mW",
  "inventory": "register",
}
COLUMNS = ["quantity", "object", "measured", "relation", "limit", "unit"]


def issued(rule):
  return DRIVERS[rule["family"]]


def public_checks(rule, plan):
  kernel = issued(rule).kernel
  kernel.validate(rule)
  checks, quality = kernel.assess(rule, plan)
  rows = []
  for item in checks:
    key = item["rule"]
    v = item["actual"]
    target = item["required"]
    if key in RELATION:
      x, sign, y = v, RELATION[key], target
    elif key == "periodic":
      x, sign, y = v["start"], "=", v["end"]
    elif key == "instantaneous":
      x, sign, y = v["supplement_mw"], "<=", target["flow_mw"]
    else:
      check(key == "inventory", "Unknown row")
      x, sign, y = v["high"], "<=", target["capacity"]
    check((item["status"] == "pass") == {"=": x == y, ">=": x >= y, "<=": x <= y}[sign], "Incorrect relation")
    unit = UNITS[key] if UNITS[key] != "register" else f"register ({v['quantum']}/60000000 J)"
    rows.append([key, item["objects"], x, sign, y, unit])
  if issued(rule) is indexed:
    value = sum(r[2] for r in rows if r[0] == "cycle_budget")
    unit = "cycles"
  elif issued(rule) is corridors:
    terms = rule["study"]
    value = 0
    for k, (code, length) in enumerate(zip(plan[0], terms["lengths_m"], strict=True)):
      m, _, _, _, rate = kernel.section(terms, code)
      value += (m * rate + sum(line[k] for line in plan[1:]) * terms["cable_charge_per_m"]) * length
    unit = "installed_cost"
  else:
    n, b, *flags = plan
    o = rule["study"]
    value = (
      o["plant_cost"] * n
      + o["store_cost"] * b
      + sum(k * price for k, price in zip(flags, o["hourly_cost"], strict=True))
    )
    unit = "study_cost"
  check(quality is None or quality["value"] == value, "Different resource ledger")
  return dict(columns=COLUMNS, rows=rows, resources=dict(value=value, unit=unit))


def project(rule, plan):
  terms = public_checks(rule, plan)
  return dict(
    format="texsys.calculation.sheet/1",
    requirements=fingerprint(rule),
    action=fingerprint(dict(plan=plan)),
    implementation=file_sha(Path(issued(rule).kernel.__file__)),
    figures=terms,
  )


def check_sheet(rule, plan, blob):
  if blob is None:
    return "indeterminate"
  try:
    original = project(rule, plan)
  except (KeyError, ValueError, TypeError, RuntimeError):
    return "error"
  try:
    if type(blob) is not bytes or len(blob) > 1024 * 1024:
      return "fail"
    submitted = loads(blob.decode("utf8"))
    return "pass" if fingerprint(submitted) == fingerprint(original) else "fail"
  except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
    return "error"


def adjudicate(profile, certificate, plan):
  design = dict(plan=plan)
  engine = issued(profile["recipe"])
  hard, grade = engine.judge(profile, certificate, design)
  check(
    hard["status"] in {"pass", "fail"} and hard["checks"] and not hard["product_release"], "Not a complete comparison"
  )
  check(
    grade["decision"] == hard["digest"] and grade["quality_available"] == (hard["status"] == "pass"), "Wrong evaluation"
  )
  book = project(profile["recipe"], plan)
  return dict(
    decision=hard["digest"],
    merit=grade["digest"],
    candidate=hard["candidate"],
    state=hard["status"],
    value=grade["value"],
    at_bound=grade["rewards"]["at_bound"],
    failures=[c["rule"] for c in hard["checks"] if c["status"] == "fail"],
    sheet=book,
  )


def rank(a, b):
  check(
    {a["state"], b["state"]} <= {"pass", "fail"} and (a["state"] == "pass" or b["state"] == "pass"),
    "Missing eligible plan",
  )
  if a["state"] != b["state"]:
    return int(b["state"] == "pass")
  check(a["value"] != b["value"], "Indistinguishable alternatives")
  return int(b["value"] < a["value"])
