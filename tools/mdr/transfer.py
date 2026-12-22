"""在已验证的设施交付包上重建应交差异，不把稳态 TCS 或混合水温转换为停电测点。"""

from collections import Counter
from math import isclose

from texsys.evidence import canonical_digest, file_digest

from .assessment import assess_temperature, pump_check, valve_checks
from .capacity import capacity
from .register import evidence, external_sources, impact, read, register


def inputs(delivery):
  def project(name):
    return read(delivery / "src" / (name + ".json"))

  def spatial(name):
    return read(delivery / "build/datacenter-reference/spatial" / (name + ".json"))

  def view(name):
    return read(delivery / (name + ".json"))["data"]

  selection = view("selection")
  container = next(info for info in selection["modules"].values() if info["component"] == "ItContainer")
  module = read(delivery / container["exports"]["entry"])
  return {
    "scale": project("design-basis")["scale"],
    "system": project("system.sdl")["components"]["ReferenceDesign"],
    "module": module["components"]["ItContainer"],
    "power": spatial("power-study"),
    "water": spatial("fws-network-study"),
    "air": spatial("air-study"),
    "secondary": spatial("tcs-study"),
    "assets": selection["assets"],
    "curve": project("tcs-study"),
    "catalog": project("selection-library"),
    "valves": selection["valves"],
    "substitutions": selection["substitutions"],
    "assurance": view("assurance"),
    "simulation": view("transient"),
    "sheet": view("sheets")["tcs-system"],
  }


def characterize(data, documents):
  cfg = data["curve"]
  curve = {k: cfg[k] for k in ("cdu_reference_flow_l_s", "cdu_shutoff_kpa", "cdu_head_kpa_at_reference_flow")}
  pumps = {}
  for pod, result in data["secondary"]["cases"]["normal"]["pods"].items():
    name = pod + "/Cdu" + result["available_side"]
    point = pump_check(result, curve, cfg["pressure_reserve_kpa"])
    if point["status"] == "pass" and not isclose(point["available_kpa"], result["cdu_available_kpa"], abs_tol=1e-7):
      raise ValueError(f"{name} 与专业求解器压头不一致")
    pumps[name] = point
  name = "Liebert XDU 1350"
  ref, _, fields, limits = data["catalog"]["parts"][name]
  candidates = {}
  for row in data["substitutions"]:
    if row["model"] == name and row["target"] in pumps:
      key = row["target"]
      margin = min(a - b for a, b in zip(data["assets"][key]["size_mm"], fields["size_mm"], strict=True))
      if row["unit"] != "mm" or not isclose(margin, row["margin"]) or (margin < 0 and row["status"] != "excluded"):
        raise ValueError(f"{key} 候选包络复核不符")
      candidates[key] = {"margin_mm": margin, "fit": row["status"]}
  if set(candidates) != pumps.keys():
    raise ValueError("缺少在用设备的换型对照")
  return {
    "documents": documents,
    "assumed_curve_source": "src/tcs-study.json",
    "state": cfg["state"],
    "pumps": pumps,
    "catalog_trial": {
      "model": name,
      "source": data["catalog"]["sources"][ref],
      "values": fields,
      "scope": limits,
      "by_instance": candidates,
      "manufacturer_confirmation": None,
    },
    "valves": valve_checks(data["catalog"], data["valves"]),
  }


def _equipment(points):
  statuses = [r["status"] for r in points["pumps"].values()]
  if any(doc["status"] != "matched" for doc in points["documents"].values()):
    statuses.append("indeterminate")
  statuses.extend(r["status"] for r in points["valves"]["points"].values())
  result = "fail" if "fail" in statuses else "indeterminate" if "indeterminate" in statuses else "pass"
  return evidence(result, "src/tcs-study.json", points)


def _rules(assurance):
  clauses = {}
  for row in assurance["clauses"]:
    clauses[row["id"]] = {
      "locator": row["locator"],
      "machine": row["status"],
      "applicability": row["applicability"],
      "review": "pending" if row["applicability"] == "pending" else "needs-confirmation",
    }
  return {
    "clauses": clauses,
    "standards": assurance["standards"],
    "practice": {v["id"]: v["base_status"] for v in assurance["practice"]},
    "scope": assurance["scope"],
  }


def _sources(path, contract, data, ledger, proposal, documents):
  d = path / "build/delivery"
  criteria = contract["criteria"]
  simulation = data["simulation"]
  case = simulation["cases"][criteria["scenario"]]
  settings = simulation["settings"]
  transfer = {
    "quantity": simulation["trace_columns"][1],
    "pods": sorted(ledger["pods"]),
    "racks": sorted({row.split("/")[1] for row in ledger["racks"]}),
    "rack_kw": data["scale"]["rack_load_kw"],
    "unit": "degC",
    "scenario": criteria["scenario"],
    "blackout_s": case["blackout_s"],
    "trace_digest": canonical_digest(case["trace"]),
    "model": simulation["model"],
    "limits": simulation["limits"],
    "sample_s": settings["sample_s"],
    "end_s": settings["duration_s"],
    "peak_c": case["peak_c"],
    "peak_s": case["peak_s"],
    "error_k": case["error_k"],
  }
  # A standby machine in the normal solution does not establish its actual isolation during an outage.
  secondary = assess_temperature(criteria, transfer, proposal=proposal.get("criteria", {}))
  sheet = data["sheet"]
  if sheet["drawing_number"] != "AIDC-M-018" or not sheet["file"].startswith("build/drawings/sheets/"):
    raise ValueError("二次侧图纸身份失配")
  src = {
    "criteria": evidence("indeterminate", "mdr/transfer.json#/criteria", criteria),
    "balance": evidence(ledger["status"], "capacity.json", {"digest": canonical_digest(ledger), **ledger["totals"]}),
    "mixed": evidence(case["status"], "transient.json#/data/cases/transfer", transfer),
    "secondary": evidence(secondary["assessment"], "D16/tcs_supply_c", secondary, present=False),
    "equipment": _equipment(characterize(data, documents)),
    "diagram": evidence("pass", sheet["drawing_number"], {**sheet, "artifact": file_digest(d / sheet["file"])}),
    "rules": evidence("indeterminate", "assurance.json", _rules(data["assurance"])),
    **external_sources(path / "mdr", contract["external"]),
  }
  for key, locator in {
    "book": "calculations.json",
    "geometry": "build/ifc/aidc-coordination.sources.json",
    "materials": "equipment.csv",
  }.items():
    src[key] = evidence("pass", locator, file_digest(d / locator))
  return src


def _changes(contract, data, sources, baseline, trials):
  sheet = sources["diagram"]
  revised = {**sheet["detail"], "revision": trials["sheet_revision"]}
  title = register(contract, {**sources, "diagram": evidence("pass", sheet["locator"], revised)})
  change = trials["pump"]
  name = change["instance"]
  pumps = sources["equipment"]["detail"]["pumps"]
  if name not in pumps:
    raise ValueError("替换对象未绑定运行侧")
  current = data["secondary"]["cases"]["normal"]["pods"][name.split("/")[0]]
  update = pump_check(current, change.get("curve"), data["curve"]["pressure_reserve_kpa"])
  detail = {**sources["equipment"]["detail"], "pumps": {**pumps, name: update}}
  changed = register(contract, {**sources, "equipment": _equipment(detail)})
  return {
    "scope": trials["scope"],
    "basis": "isolated-inputs",
    "title": {**impact(baseline, title), "before": sheet["detail"]["revision"], "after": revised["revision"]},
    "replacement": {
      **impact(baseline, changed),
      "instance": name,
      "basis": change["basis"],
      "before": pumps[name],
      "after": update,
    },
  }


def review(path, contract, proposal, trials, data, identity):
  ledger = capacity(data, contract["criteria"])
  sources = _sources(path, contract, data, ledger, proposal, identity["documents"])
  current = register(contract, sources)
  changes = _changes(contract, data, sources, current, trials)
  differs = canonical_digest(proposal) != canonical_digest(contract)
  counts = Counter(row["assessment"] for row in current["items"].values() if row["delivery"] != "future")
  status = "fail" if differs or counts["fail"] else "indeterminate" if current["blocked"] else "pass"
  context = {"baseline": identity, "source_digests": {k: v["digest"] for k, v in sources.items()}}
  return {
    "summary": {
      "status": status,
      "snapshot": canonical_digest(context),
      "basis_changed": differs,
      "engineering_release": False,
      "authorization": "research-only",
      "temperature": sources["secondary"]["detail"]["raw_status"],
      "balance": ledger["status"],
      "delivery": current["delivery"],
      "assessments_due": dict(counts),
    },
    "register": {**{k: v for k, v in contract.items() if k != "items"}, **current},
    "capacity": ledger,
    "evidence": {"identity": identity, "sources": sources},
    "impact": changes,
  }
