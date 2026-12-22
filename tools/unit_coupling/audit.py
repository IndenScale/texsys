"""独立判定热量、流量、信号和恢复承诺。现场栏不从仿真值填充。"""

from bisect import bisect_right
from math import dist
from texsys.status import combine_statuses
from texsys.evidence import finite_scalar

from .simulation import point, protected


def plug_flow(ctx, run):
  """对恒流绝热供液管，独立沿特征线计算 TT 到 TT 延时。不依赖有限体积矩阵。"""
  active = run["active"]
  data = ctx["data"]
  h = data["trials"]["catalog"]["hydraulic"][active]
  src = point(active)
  rows = run["trace"]
  if any(r["closed"] or not r["pump_running"] for r in rows):
    return {"status": "not-applicable", "reason": "非连续定流量"}
  if any(not finite_scalar(r["physical"].get(k)) for r in rows for k in protected(ctx,active)):
    return {"status":"indeterminate","reason":"缺少连续的供液输入"}
  pipes = data["layout"]["pipes"]
  points = data["assembly"]["points"]
  times = [r["t"] for r in rows]
  temps = [r["physical"][src] for r in rows]

  def at(t):
    if t <= times[0]:
      return temps[0]
    i = bisect_right(times, t) - 1
    return temps[i] + (temps[i + 1] - temps[i]) * (t - times[i]) / (times[i + 1] - times[i])

  results = {}
  for lane, item in h["lanes"].items():
    dest = point(lane)
    travel = 0.0
    for edge in item["path"]:
      if not edge.startswith("supply/"):
        continue
      p = pipes[edge]
      a, b = p["points_m"]
      length = dist(a, b)
      if p["role"] != "header":
        length = dist(a, points[edge + "/TT"]["location_m"])
      diameter = p["hydraulic_section"]["inside_m"]
      area = 3.141592653589793 * diameter**2 / 4
      travel += length * area * 60000 / h["segments"][edge]["lpm"]
    reference = [at(t - travel) for t in times]
    diff = [abs(r["physical"][dest] - v) for r, v in zip(rows, reference, strict=True)]
    limit = ctx["e10"]["maximum_supply_c"]
    results[dest] = {
      "travel_s": travel,
      "max_difference_k": max(diff),
      "peak_c": max(reference),
      "first_above_s": next((t for t, v in zip(times, reference) if v > limit), None),
    }
  return {
    "status": "compared",
    "source": src,
    "paths": results,
    "limitation": "仅复核连续定流量下绝热供液输运，输入取活动 CDU 测点模拟值并线性插值。不能校验该机组或冷板本身。",
  }


def spans(samples, window_end):
  if not samples:
    return []
  groups = []
  for t in samples:
    if not groups or t != groups[-1]["last_s"] + 1:
      groups.append({"first_s": t, "last_s": t, "count": 1})
    else:
      groups[-1]["last_s"] = t
      groups[-1]["count"] += 1
  for g in groups:
    g["sample_span_s"] = g["last_s"] - g["first_s"]
    g["right_censored"] = g["last_s"] == window_end
  return groups


def assess(ctx, case, run, coarse, refined):
  """固定验收对象、测点和时窗，另对传感器、模型误差作三值判定。"""
  e = ctx["e10"]
  active = case.get("active", "XDU-01")
  rail = case.get("rail", "A")
  keys = protected(ctx, active)
  lanes = keys[1:]
  limit = e["maximum_supply_c"]
  rows = run["trace"]
  end = e["end_s"]
  problems = []
  missing = []
  if not rows or any(
    r["id"] != case["id"] or r["active"] != active or r["rail"] != rail for r in (run, coarse, refined)
  ):
    raise ValueError("工况对象或审查依据不一致")
  if any(r["t"] != e["start_s"] + i for i, r in enumerate(rows)):
    raise ValueError("采样时轴不连续")
  if (
    coarse["step_s"] != run["step_s"] * 2
    or refined["mesh"] != 2 * run["mesh"]
    or coarse["mesh"] != run["mesh"]
    or refined["step_s"] != run["step_s"]
  ):
    raise ValueError("时间或空间复核不独立")
  if rows[-1]["t"] < end:
    missing.append("thermal-domain-or-time-window")
  bounds = {
    k: {
      "physical": [],
      "observed": [],
      "uncertain": [],
      "hidden": [],
      "unavailable": [],
      "peak_c": None,
      "peak_reading_c": None,
      "peak_s": None,
      "max_numerical_k": 0.0,
      "max_drift_k": 0.0,
    }
    for k in keys
  }
  status = {"temperature": "pass", "observation": "pass", "power": "pass", "flow": "pass", "sequence": "pass"}

  def note(gate, code, t, key=None, **values):
    status[gate] = "fail"
    problems.append({"gate": gate, "reason": code, "at_s": t, "point": key, **values})

  def unknown(gate, code):
    if status[gate] != "fail":
      status[gate] = "indeterminate"
    if code not in missing:
      missing.append(code)

  if missing:
    unknown("temperature", "incomplete-thermal-trace")
  max_dt = max_mesh = 0.0
  timed = {}
  affected = set()
  if case["type"] == "transfer":
    event = run["events"]
    if event.get("qualified_s", end + 1) > e["backup_limit_s"]:
      note("power", "source-late", e["backup_limit_s"])
    if event.get("open_proof_s", end + 1) > e["stroke_limit_s"]:
      note("sequence", "valve-not-open", e["stroke_limit_s"], ctx["model"]["store"]["valve"])
    if event.get("first_delivery_interval_s", end + 1) >= e["stroke_limit_s"]:
      note("sequence", "no-discharge", e["stroke_limit_s"], ctx["model"]["store"]["asset"])
    if "plant_permit_s" in event and (
      "qualified_s" not in event or event["plant_permit_s"] < event["qualified_s"] + e["minimum_restart_s"]
    ):
      note("sequence", "premature-restart", event["plant_permit_s"])
    if "plant_permit_s" not in event:
      unknown("sequence", "no-restart-observed")
    if "ups_empty_s" in event:
      note("power", "loss-of-service", event["ups_empty_s"])
      affected.update(e["racks"])
  recovered = []
  witness = []

  high_load = e["rack_kw"] * len(e["racks"])
  hold = e["recovered_hold_s"]
  start = max([0, case.get("load_s", 0), case.get("window_s", [0, 0])[1]])
  if case["type"] == "transfer":
    start = max(start, run["events"].get("full_capacity_s", end + 1))
  for idx, r in enumerate(rows):
    t = r["t"]
    if t < 0:
      continue
    cycle = case["type"] == "cycle" and 0 <= t < case.get("load_s", 0)
    required = 0 if cycle else high_load
    confirmed_by_meter = True
    valid = r["state"] == "RUN" and not cycle and t >= start
    in_window = t <= end
    if required != r["demand_kw"]:
      raise ValueError("候选工况删减了受保障负载")
    if r["it_kw"] != required:
      if in_window and status["power"] != "fail":
        note("power", "it-interruption", t, kw=required - r["it_kw"])
      valid = False
      affected.update(e["racks"])
    for key in lanes:
      lane = key.split("/", 1)[1].removesuffix("/drop/TT")
      threshold = ctx["data"]["trials"]["catalog"]["hydraulic"][active]["lanes"][lane]["lpm"] * e["flow_fraction_min"]
      ft = key[:-2] + "FT"
      flow = r["physical"].get(ft)
      if not finite_scalar(flow):
        if in_window:
          unknown("flow", "missing-flow:" + ft)
        valid = False
      elif required and flow < threshold:
        if in_window and ft not in timed:
          note("flow", "low-flow", t, ft, lpm=flow, minimum_lpm=threshold)
        timed.setdefault(ft, []).append(t)
        affected.add(lane.split("/")[0])
        valid = False
    if r["bad_quality"]:
      valid = False
      if in_window:
        for key in r["bad_quality"]:
          unknown("observation", "quality:" + key)
    for key in keys:
      b = bounds[key]
      v = r["physical"].get(key)
      measured = r["readings"].get(key)
      others = [rep["trace"][idx] if idx < len(rep["trace"]) else None for rep in (coarse, refined)]
      if not finite_scalar(v) or any(
        o is None or o["t"] != t or not finite_scalar(o["physical"].get(key)) for o in others
      ):
        if in_window:
          unknown("temperature", "incomplete-comparison:" + key)
        valid = False
        continue
      dt, mesh = [abs(o["physical"][key] - v) for o in others]
      uncertainty = dt + mesh
      if v + uncertainty > e["recovered_supply_c"]:
        valid = False
      if (
        not finite_scalar(measured)
        or measured + e["sensor_error_k"] > e["recovered_supply_c"]
        or abs(v - measured) > e["sensor_error_k"]
      ):
        confirmed_by_meter = False
      if not in_window:
        continue
      max_dt = max(max_dt, dt)
      max_mesh = max(max_mesh, mesh)
      b["max_numerical_k"] = max(b["max_numerical_k"], uncertainty)
      if b["peak_c"] is None or v > b["peak_c"]:
        b.update(peak_c=v, peak_s=t)
      if v - uncertainty > limit:
        if not b["physical"]:
          note("temperature", "high-supply", t, key, temperature_c=v, uncertainty_k=uncertainty)
        b["physical"].append(t)
        if key == keys[0]:
          affected.update(e["racks"])
        else:
          affected.add(key.split("/")[1])
      elif v + uncertainty > limit:
        b["uncertain"].append(t)
        unknown("temperature", "temperature-band:" + key)
      if not finite_scalar(measured) or key in r["bad_quality"]:
        b["unavailable"].append(t)
        unknown("observation", "missing-reading:" + key)
        valid = False
        continue
      err = e["sensor_error_k"]
      if b["peak_reading_c"] is None or measured > b["peak_reading_c"]:
        b["peak_reading_c"] = measured
      b["max_drift_k"] = max(b["max_drift_k"], abs(v - measured))
      if abs(v - measured) > err:
        unknown("observation", "outside-reading-error:" + key)
      if measured - err > limit:
        if not b["observed"]:
          note("observation", "high-reading", t, key, reading_c=measured)
        b["observed"].append(t)
      elif measured + err > limit:
        unknown("observation", "reading-band:" + key)
      if v - uncertainty > limit and measured + err <= limit:
        if not b["hidden"]:
          note("observation", "masked-exceedance", t, key, temperature_c=v, reading_c=measured)
        b["hidden"].append(t)
    if valid:
      recovered.append(t)
      if confirmed_by_meter:
        witness.append(t)

  in_time = spans([t for t in recovered if t <= end], min(end, rows[-1]["t"]))
  by_deadline = any(g["right_censored"] and g["sample_span_s"] >= hold for g in in_time) and rows[-1]["t"] >= end
  metered = spans([t for t in witness if t <= end], min(end, rows[-1]["t"]))
  if by_deadline and not any(g["right_censored"] and g["sample_span_s"] >= hold for g in metered):
    unknown("observation", "recovery-reading-band")
  groups = spans(recovered, rows[-1]["t"])
  restored = next((g for g in groups if g["sample_span_s"] >= hold and g["right_censored"]), None)
  meter = next((g for g in spans(witness, rows[-1]["t"]) if g["sample_span_s"] >= hold and g["right_censored"]), None)
  confirmed = restored["first_s"] + hold if restored else None
  status["recovery"] = "pass" if by_deadline else "indeterminate" if rows[-1]["t"] < end else "fail"
  if status["recovery"] == "fail":
    note("recovery", "not-recovered-by-deadline", end)
  elif status["recovery"] == "indeterminate":
    missing.append("recovery-not-observed")
  problems.sort(key=lambda v: (v["at_s"], v["reason"], v["point"] or ""))
  for b in bounds.values():
    for field in ("physical", "observed", "uncertain", "hidden", "unavailable"):
      b[field] = spans(b[field], min(end, rows[-1]["t"]))
  temp = next((r for r in problems if r["reason"] == "high-supply"), None)
  if status["recovery"] == "fail" and case["type"] == "transfer":
    affected.update(e["racks"])
  return {
    "status": combine_statuses(status.values()),
    "gates": status,
    "first_issue": problems[0] if problems else None,
    "first_temperature": temp,
    "problems": problems,
    "gaps": missing,
    "points": bounds,
    "low_flow": {k: spans(times, rows[-1]["t"]) for k, times in timed.items()},
    "affected_racks": sorted(affected),
    "affected_it_kw": len(affected) * e["rack_kw"],
    "unserved_it_kwh": run["balance"]["it_unserved_kj"] / 3600,
    "recovered_from_s": restored["first_s"] if restored else None,
    "recovery_confirmed_s": confirmed,
    "meter_confirmed_s": meter["first_s"] + hold if meter else None,
    "peak_c": max((x["peak_c"] for x in bounds.values() if x["peak_c"] is not None), default=None),
    "max_step_difference_k": max_dt,
    "max_mesh_difference_k": max_mesh,
    "transport": plug_flow(ctx, run),
  }
