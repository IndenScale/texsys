"""按受控测点和时间网格裁决。候选设置与工程证据分开。"""

from math import fsum, isclose
from pathlib import Path
from urllib.parse import urlsplit

from texsys.evidence import canonical_digest, file_digest, finite_scalar


def assess_temperature(criteria, observation, *, proposal=None):
  """只检验规定的采样点，不用插值补齐缺测或推断连续时间峰值。"""
  desired = {"quantity", "unit", "scenario", "blackout_s", "plant_out", "active_side", "racks", "pods", "rack_kw"}
  start, end, step = (criteria[k] for k in ("start_s", "end_s", "step_s"))
  if (
    not all(type(v) is int for v in (start, end, step))
    or step < 1
    or end <= start
    or (end - start) % step
    or (end - start) // step > 100_000
    or not finite_scalar(criteria["maximum"])
  ):
    raise ValueError("验收时窗或上限无效")
  points = {p + "/Cdu" + criteria["active_side"] + ".tcs_supply" for p in criteria["pods"]}
  if (
    not points
    or len(points) != len(criteria["pods"])
    or not criteria["racks"]
    or len(set(criteria["racks"])) != len(criteria["racks"])
    or not finite_scalar(criteria["rack_kw"])
    or criteria["rack_kw"] <= 0
  ):
    raise ValueError("受保护供液测点为空或重复")
  changes = (
    []
    if proposal is None
    else sorted(
      k
      for k in proposal.keys() | criteria.keys()
      if k not in proposal or k not in criteria or canonical_digest(proposal[k]) != canonical_digest(criteria[k])
    )
  )
  gaps, failures, peaks = [], [], {}
  evidence_scope = {key: observation.get(key) for key in sorted(desired)}
  for key in sorted(desired):
    if evidence_scope[key] != criteria[key] or isinstance(evidence_scope[key], bool):
      gaps.append({"field": key, "observed": evidence_scope[key], "required": criteria[key]})
  bound = not gaps
  readings = observation.get("series", {})
  if set(readings) != points:
    gaps.append({"missing_points": sorted(points - readings.keys()), "extra_points": sorted(readings.keys() - points)})
  if bound:
    for point in sorted(points & readings.keys()):
      samples = readings[point]
      peak = None
      first = None
      if len(samples) != (end - start) // step + 1:
        gaps.append({"point": point, "samples": len(samples)})
      for n, (t, value, error) in enumerate(samples):
        if (
          not finite_scalar(t)
          or t != start + n * step
          or t > end
          or not finite_scalar(value)
          or not finite_scalar(error)
          or error < 0
        ):
          gaps.append({"point": point, "invalid_sample": n})
          continue
        if peak is None or value > peak["temperature_c"]:
          peak = {"time_s": t, "temperature_c": value, "error_k": error}
        if value - error > criteria["maximum"]:
          if first is None:
            first = {"point": point, "time_s": t, "temperature_c": value, "error_k": error}
        elif value + error > criteria["maximum"] and not any(g.get("uncertain") == point for g in gaps):
          gaps.append({"uncertain": point, "time_s": t})
      if first:
        failures.append(first)
      peaks[point] = peak
  raw = "fail" if failures else "indeterminate" if gaps else "pass"
  return {
    "raw_status": raw,
    "criteria_digest": canonical_digest(criteria),
    "differences": changes,
    "assessment": "fail" if changes else raw,
    "gaps": gaps,
    "sampled_peaks": peaks,
    "first_exceedances": sorted(failures, key=lambda f: (f["time_s"], f["point"])),
    "observation_digest": canonical_digest(observation),
    "authority": "research-only",
  }


def pump_check(pod, curve, reserve_kpa):
  """限定相同二次侧流量和系统阻力，只复核候选泵曲线，不改变项目源。"""
  flow = 1000 * fsum(r["flow_m3_s"] for r in pod["racks"].values())
  if not finite_scalar(flow) or flow <= 0 or not finite_scalar(reserve_kpa) or reserve_kpa < 0:
    raise ValueError("二次侧工况无效")
  result = {"flow_l_s": flow, "curve": curve, "reserve_kpa": reserve_kpa}
  fields = ("cdu_reference_flow_l_s", "cdu_shutoff_kpa", "cdu_head_kpa_at_reference_flow")
  if not curve or any(k not in curve for k in fields):
    return {**result, "status": "indeterminate", "reason": "missing-curve"}
  rated, shutoff, head = (curve[k] for k in fields)
  if not all(finite_scalar(q) and q > 0 for q in (rated, shutoff, head)) or head >= shutoff:
    raise ValueError("候选泵曲线无效")
  if flow > rated:
    return {**result, "status": "indeterminate", "reason": "outside-curve"}
  available = shutoff * (1 - (flow / rated) ** 2) + head * (flow / rated) ** 2
  required = pod["cdu_required_kpa"]
  if not finite_scalar(required) or required <= 0:
    raise ValueError("二次侧压降无效")
  margin = available - required - reserve_kpa
  return {
    **result,
    "available_kpa": available,
    "required_kpa": required,
    "margin_kpa": margin,
    "status": "pass" if margin >= 0 else "fail",
  }


def valve_checks(library, valves):
  """从厂商表定位型号并重算每个项目阀位的参考压差。"""
  family = library["valve_family"]
  by_code = {}
  for i, line in enumerate(family["variants"]):
    item = dict(zip(family["fields"], line, strict=True))
    if item["code"] in by_code:
      raise ValueError("阀门型号重复")
    by_code[item["code"]] = (i, item)
  comparisons = {}
  for name, valve in valves.items():
    code, flow = valve["model"], valve["flow_m3_h"]
    if code not in by_code:
      comparisons[name] = {"model": code, "status": "indeterminate", "reason": "missing-variant"}
      continue
    index, item = by_code[code]
    kv = item["kvs_m3_h"]
    if not finite_scalar(kv) or kv <= 0 or not finite_scalar(flow) or flow < 0:
      raise ValueError("Kvs 或流量无效")
    dp = 100 * (flow / kv) ** 2
    ok = item["dn"] == valve["dn"] and isclose(dp, valve["candidate_kpa"], rel_tol=1e-9, abs_tol=1e-9)
    comparisons[name] = {
      "model": code,
      "dn": item["dn"],
      "flow_m3_h": flow,
      "kvs_m3_h": kv,
      "drop_kpa": dp,
      "segment": valve["segment"],
      "source": f"src/selection-library.json#/valve_family/variants/{index}",
      "status": "pass" if ok else "fail",
    }
  return {
    "source": library["sources"][family["source"]],
    "model": family["model"],
    "conditions": family["basis"],
    "points": comparisons,
    "manufacturer_confirmation": None,
    "model_error_kpa": None,
  }


def catalog_basis(library, originals):
  """限制在已人工对照过的两个样本。校验资料身份和页码，不从工作点生成性能曲线。"""
  projection = {
    "documents": library["documents"],
    "sources": {k: library["sources"][k] for k in ("DAN", "VER")},
    "valve_family": library["valve_family"],
    "cdu": library["parts"]["Liebert XDU 1350"],
  }
  documents = {}
  for ref, source in projection["sources"].items():
    doc = projection["documents"][ref]
    name = doc["file"]
    path = originals / name
    if not name or Path(name).name != name or path.resolve() != path:
      raise ValueError(f"{ref} 原件路径无效")
    count = doc["pages"]
    pages = [page for page, _ in doc["fields"].values()]
    url = urlsplit(source[1])
    if (
      type(count) is not int
      or not pages
      or any(type(p) is not int or not 1 <= p <= count for p in pages)
      or (url.fragment and url.fragment not in {f"page={p}" for p in pages})
    ):
      raise ValueError(f"{ref} 原件页码不符")
    observed = file_digest(path) if path.is_file() else None
    if observed is not None and observed != doc["sha256"]:
      raise ValueError(f"{ref} 原件与已核版本摘要不符")
    documents[ref] = {
      **doc,
      "source": source,
      "observed": observed,
      "status": "matched" if observed else "missing",
      "manufacturer_confirmation": None,
    }
  return canonical_digest(projection), documents
