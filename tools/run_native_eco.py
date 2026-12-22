"""在独立工程中复算 T04 的五个原生设计状态，保留输入、判定和逐对象派生证据。"""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import tomllib
from typing import Any

from texsys.dependencies import lock_project
from texsys.locked_assets import locked_module, locked_package_roots
from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.harbor_grader import _check_design_invariants
from texsys.judge_engine import _discover_judge_provider, run_judge
from texsys.overlays import load_overlay_bundle

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / "benchmarks/harbor/tasks/t04-s2-density-upgrade-eco"
SOURCE = TASK / "environment/workspace"
DESIGN = "src/derived-design.json"
BASELINE = ROOT / "examples/aidc-judge-benchmarks/s2-10mw-liquid-superpod" / DESIGN
PDK = "aidc-vendor-pdk"

# 预期来自 T04 任务书、两个具名机柜和失去接头资格依据后的跨域依赖关系。
# 刻意不从求解器输出推导预期。相同规则作用于不同对象时分别计数。
OVERLOAD = ("EEO-BRANCH-AMPACITY-001", "DC-BUS-1")
DROP = ("RULE-PROFILE-MAX_BUSWAY_VDROP_PCT", "electrical_network.max_vdrop_pct")
COUPLERS = [("FRC-COUPLER-BRANCH-001", f"SU1-RK0{i}-MANIFOLD") for i in (1, 2)]
BALANCES = [("TRC-ENERGY-BALANCE-001", f"SU1-RK0{i}-BAL") for i in (1, 2)]
MISSING = [("unknown-coupler-family", "SU1-RK01-MANIFOLD"), ("missing-frc-heat-export", "SU1-RK01-BAL")]
EXPECTATIONS = {
  "baseline": ("pass", [], []),
  "upgrade": ("fail", [*COUPLERS, *BALANCES, DROP, OVERLOAD], []),
  "partial": ("fail", [DROP, OVERLOAD], []),
  "repaired": ("pass", [], []),
  "missing": ("indeterminate", [], MISSING),
}


def _read(path: Path) -> dict[str, Any]:
  return json.loads(path.read_text(encoding="utf-8"))


def _by_id(items: list[dict], key: str) -> dict:
  item, = [item for item in items if item["id"] == key]
  return item


def designs() -> dict[str, dict]:
  baseline = _read(BASELINE)
  upgrade = _read(SOURCE / DESIGN)
  partial = deepcopy(upgrade)
  for rack in partial["racks"]:
    rack["branch_count"] = 24
  repaired = deepcopy(partial)
  _by_id(repaired["hydraulic_network"]["pipes"], "HDR-N")["diameter_mm"] = 200.0
  _by_id(repaired["electrical_network"]["branches"], "DC-BUS-1").update(r_ohm=0.0012, ampacity_a=5500.0)
  missing = deepcopy(repaired)
  # 删除或显式留空均须阻断热平衡。
  _by_id(missing["racks"], "SU1-RK01")["coupler_family"] = ""
  return dict(baseline=baseline, upgrade=upgrade, partial=partial, repaired=repaired, missing=missing)


def _stage(work: Path, spec: dict) -> dict:
  """只重定位 T04 本身的依赖，逐包校验摘要。"""
  shutil.copytree(SOURCE, work, ignore=shutil.ignore_patterns("build", ".texsys", "__pycache__"))
  for name, expected in spec["initial_file_hashes"].items():
    if file_digest(work / name) != f"sha256:{expected}":
      raise ValueError(f"T04 初始文件摘要不符：{name}")
  original = tomllib.loads((work / "texsys.lock").read_text(encoding="utf-8"))
  expected = {i["name"]: i["digest"] for i in original["packages"]}
  if expected != spec["expected_manifest"]["locked_packages"]:
    raise ValueError("T04 依赖锁与 grader_spec 不一致。")

  if PDK not in expected:
    raise ValueError("T04 未锁定厂商 PDK。")
  manifest = work / "texsys.toml"
  text = manifest.read_text(encoding="utf-8").replace("/opt/texsys/packages/", f"{ROOT}/packages/")
  manifest.write_text(text, encoding="utf-8")
  actual = {p.name: p.digest for p in lock_project(work).packages}
  if actual != expected:
    changed = sorted(k for k in actual.keys() | expected.keys() if expected.get(k) != actual.get(k))
    raise ValueError(f"隔离副本与锁定的依赖摘要不符：{', '.join(changed)}")
  return {
    "task_lock_digest": file_digest(SOURCE / "texsys.lock"),
    "grader_spec_digest": file_digest(TASK / "tests/grader_spec.json"),
    "baseline_file_digest": file_digest(BASELINE),
    "upgrade_file_digest": file_digest(SOURCE / DESIGN),
    "placement_digest": file_digest(work / "assets/rack-placements.json"),
    "locked_packages": actual,
    "judge_engine_digest": file_digest(ROOT / "src/texsys/judge_engine.py"),
    "uv_lock_digest": file_digest(ROOT / "uv.lock"),
  }


def _compare(key: str, report: dict) -> dict:
  verdict, violations, unresolved = EXPECTATIONS[key]
  expected = {
    "verdict": verdict,
    "violations": [{"rule": rule, "target": target} for rule, target in violations],
    "unresolved": [{"reason": reason, "target": target} for reason, target in unresolved],
  }
  checks = {
    "verdict": report["verdict"] == verdict,
    "violations": sorted((v["rule"], v["target"]) for v in report["violations"]) == sorted(violations),
    "unresolved": sorted((u["reason"], u["target"]) for u in report["unresolved"]) == sorted(unresolved),
    "hard_gate": report["hard_gate"] == (verdict == "pass"),
    "no_waivers": not report["waived_violations"],
    "recomputed": report["incremental_cache_hits"] == 0,
  }
  return {"expected": expected, "checks": checks}


def _inventory(doc: dict) -> dict:
  """统计模型中的机柜和并联支路，不以支路数推断接头、软管或阀门的采购数量。"""
  racks = [
    {"id": r["id"], "power_kw": r["power_kw"], "branch_count": r["branch_count"],
     "coupler_family": r["coupler_family"] or None}
    for r in doc["racks"]
  ]
  network = doc["electrical_network"]
  header = _by_id(doc["hydraulic_network"]["pipes"], "HDR-N")
  feeder = _by_id(network["branches"], "DC-BUS-1")
  pod = _by_id(network["loads"], "POD1-DC")
  return {
    "rack_count": len(racks),
    "total_it_kw": sum(r["power_kw"] for r in racks),
    "rack_model": Path(doc["pdk_refs"]["rack"]).name,
    "cdu_model": Path(doc["pdk_refs"]["cdu"]).name,
    "total_branches": sum(r["branch_count"] for r in racks),
    "racks": racks,
    "header": {k: header[k] for k in ("id", "diameter_mm")},
    "feeder": {k: feeder[k] for k in ("id", "r_ohm", "ampacity_a")},
    "pod": {k: pod[k] for k in ("id", "p_kw")},
  }


def _changes(before: dict, after: dict) -> list[dict]:
  def objects(inv: dict) -> dict:
    return {o["id"]: o for o in [*inv["racks"], inv["header"], inv["feeder"], inv["pod"]]}

  previous = objects(before)
  return [
    {"target": target, "field": field, "before": previous[target][field], "after": value}
    for target, item in objects(after).items()
    for field, value in item.items() if previous[target][field] != value
  ]


def _reference_checks(doc: dict, metrics: dict) -> dict:
  """T04 专用独立校核。定功率直流两节点高电压根，以及 PG25 支路热平衡。"""
  network = doc["electrical_network"]
  source, = network["sources"]
  feeder, = network["branches"]
  load, = network["loads"]
  nominal_v = 1000 * _by_id(network["buses"], source["bus_id"])["base_kv"]
  supply_v = nominal_v * source["v_pu"]
  resistance = source["r_thevenin_ohm"] + feeder["r_ohm"]
  power_w = 1000 * load["p_kw"]
  voltage = (supply_v + math.sqrt(supply_v**2 - 4 * resistance * power_w)) / 2
  drop = 100 * (1 - voltage / nominal_v)
  current = power_w / voltage
  # 支路采用基准模型 12 K 设计温差；热容、快接流限为模型假设，不代表现场实测。
  cp, dt, limit = 3.92, 12.0, 9.0
  rho = doc["hydraulic_network"]["fluid"]["density_kg_m3"] / 1000
  checks = []
  for rack in doc["racks"]:
    actual = _by_id(metrics["racks"], rack["id"])
    if not rack["coupler_family"]:
      checks.append({"id": rack["id"], "branch_flow_lpm": None, "residual_kw": None, "agrees": None})
      continue
    demand = rack["power_kw"] * rack["liquid_cooling_fraction"]
    kw_per_lpm = rho * cp * dt * rack["branch_count"] / 60
    required = demand / kw_per_lpm
    deficit = max(0.0, demand - limit * kw_per_lpm)
    checks.append({
      "id": rack["id"], "branch_flow_lpm": required, "residual_kw": deficit,
      "agrees": rack["coupler_family"] == "orv3-bmqc"
      and actual["max_branch_flow_lpm"] == limit
      and abs(required - actual["branch_flow_lpm"]) <= 0.00005
      and abs(deficit - actual["residual_kw"]) <= 0.00005,
    })
  return {
    "basis": "T04 两节点定功率直流解析解与稳态支路热平衡，仅校核基准模型内部一致性。",
    "assumptions": {"cp_kj_kg_k": cp, "rho_kg_l": rho, "delta_t_k": dt, "orv3_bmqc_max_lpm": limit},
    "abs_tolerance": {"vdrop_pct": 0.00005, "current_a": 0.0005, "branch_flow_lpm": 0.00005, "residual_kw": 0.00005},
    "vdrop_pct": drop, "current_a": current,
    "ampacity_exceeded": current > feeder["ampacity_a"],
    "ampacity_scope": "独立比较 DC-BUS-1 的计算电流与输入额定载流量。T04 full 按未舍入电流复核。",
    "racks": checks,
    "electrical_agrees": bool(abs(drop - metrics["vdrop_pct"]) <= 0.00005 and abs(current - metrics["current_a"]) <= 0.0005),
  }


def _metrics(doc: dict, evidence: dict) -> dict:
  domains = evidence["domain_results"]
  frc, trc = domains["frc"], domains["trc"]
  hyd, elec = domains["hydraulic_network"], domains["electrical_network"]
  racks = []
  for rack in doc["racks"]:
    rid = rack["id"]
    mid, bid = f"{rid}-MANIFOLD", f"{rid}-BAL"
    branch = frc["checks"]["branch_couplers"].get(mid, {})
    heat = frc["cross_domain_exports"]["trc_branch_heat_deficits"].get(mid, {})
    balance = trc["checks"]["energy_balance"][bid]
    racks.append({
      "id": rid,
      "manifold_id": mid,
      "balance_id": bid,
      "pipe_id": rack["hydraulic_pipe_id"],
      "pipe_flow_lpm": hyd["pipes"][rack["hydraulic_pipe_id"]]["flow_lpm"],
      "rack_kw": rack["power_kw"],
      "branch_count": rack["branch_count"],
      "coupler_family": rack["coupler_family"] or None,
      "required_total_flow_lpm": branch.get("required_total_flow_lpm"),
      "branch_flow_lpm": branch.get("branch_flow_lpm"),
      "max_branch_flow_lpm": branch.get("max_branch_flow_lpm"),
      "liquid_heat_demand_kw": heat.get("liquid_heat_demand_kw"),
      "deliverable_liquid_heat_kw": heat.get("deliverable_liquid_heat_kw"),
      "heat_deficit_kw": heat.get("heat_deficit_kw"),
      "residual_kw": balance["residual_kw"],
      "total_accounted_kw": balance["total_accounted_kw"],
    })
  network = doc["electrical_network"]
  feeder = _by_id(network["branches"], "DC-BUS-1")
  first = _by_id(racks, "SU1-RK01")
  return {
    "racks": racks,
    "reference_rack": first["id"],
    **{k: first[k] for k in ("rack_kw", "branch_count", "branch_flow_lpm", "max_branch_flow_lpm",
                             "heat_deficit_kw", "residual_kw", "required_total_flow_lpm")},
    "pod_kw": _by_id(network["loads"], "POD1-DC")["p_kw"],
    "header_diameter_mm": _by_id(doc["hydraulic_network"]["pipes"], "HDR-N")["diameter_mm"],
    "header_flow_lpm": hyd["pipes"]["HDR-N"]["flow_lpm"],
    "header_dp_kpa": hyd["pipes"]["HDR-N"]["dp_kpa"],
    "feeder_r_ohm": feeder["r_ohm"],
    "ampacity_a": feeder["ampacity_a"],
    "current_a": elec["branches"][feeder["id"]]["current_a"],
    "vdrop_pct": max(bus["v_drop_pct"] for bus in elec["buses"].values()),
    "max_vdrop_pct": evidence["applied_rules"]["max_busway_vdrop_pct"]["value"],
  }


def _case(work: Path, key: str, doc: dict, spec: dict, provider: Any, overlays: Any) -> dict:
  roots = locked_package_roots(work)
  for ref in doc["pdk_refs"].values():
    module = locked_module(roots, ref)
    if not module.is_relative_to((ROOT / "packages" / PDK).resolve()) or not (module / "module.toml").is_file():
      raise ValueError(f"{key} 的设备引用不在锁定厂商库内：{ref}")
  write_json(work / DESIGN, doc)
  if key != "baseline" and (errors := _check_design_invariants(work, spec)):
    raise ValueError(f"{key} 不满足 T04 工程边界：{errors}")
  report = run_judge(work, mode="full", write_outputs=False)
  # judge 的公开报告只保留派生摘要。再次调用同一锁定提供者，核对后才展示分域量值。
  source = provider.find_design_document(work, "src")
  evidence = provider.verify(work, source.document, overlays, mode="full", design_source=source.metadata)
  digest = canonical_digest(doc)
  if (
    digest != report["design_source"]["document_digest"]
    or digest != evidence["design_digest"]
    or report["overlay_digest"] != overlays.digest()
    or report["derivation_digest"] != evidence["derivation_manifest"]["manifest_digest"]
    or report["verdict"] != evidence["status"]
    or any(report[k] != evidence[k] for k in ("violations", "unresolved"))
  ):
    raise ValueError(f"{key} 的输入、判定或派生证据不一致。")
  metrics = _metrics(doc, evidence)
  refs = _reference_checks(doc, metrics)
  comparison = _compare(key, report)
  comparison["checks"].update(
    electrical=refs["electrical_agrees"],
    thermal=all(r["agrees"] is not False for r in refs["racks"]),
    unknown_racks=[r["id"] for r in refs["racks"] if r["agrees"] is None] == (["SU1-RK01"] if key == "missing" else []),
    converged=all(evidence["domain_results"][k]["converged"] for k in ("electrical_network", "hydraulic_network")),
  )
  return {
    "id": key, "input": doc, "input_digest": digest,
    "judge": report, "evidence": evidence,
    "inventory": _inventory(doc), "reference_checks": refs,
    **{k: report[k] for k in ("verdict", "violations", "unresolved", "derivation_digest")},
    **metrics, **comparison, "matches_expected": all(comparison["checks"].values()),
  }


def _coverage(cases: list[dict]) -> dict:
  def instances(items: list[dict]) -> Counter:
    return Counter((v["rule"], v["target"]) for v in items)

  missed, extra, total = 0, 0, 0
  for case in cases:
    actual = instances(case["violations"])
    expected = instances(case["expected"]["violations"])
    total += expected.total()
    missed += (expected - actual).total()
    extra += (actual - expected).total()
  return {
    "scope": "仅按五例的预期规则和对象逐项计数。未决单列，无现场漏报率依据。",
    "expected_violations": total, "missed_violations": missed, "unexpected_violations": extra,
    "unresolved_cases": sum(c["verdict"] == "indeterminate" for c in cases),
    "unresolved_items": sum(len(c["unresolved"]) for c in cases),
    "field_false_negative_rate": None,
  }


def run_experiment() -> dict:
  spec = _read(TASK / "tests/grader_spec.json")
  with TemporaryDirectory(prefix="texsys-native-eco-") as tmp:
    work = Path(tmp) / "workspace"
    provenance = _stage(work, spec)
    provider = _discover_judge_provider(work)
    overlays = load_overlay_bundle(
      base_rules=provider.base_rules(), base_cost_quota=provider.default_cost_quota(),
      preset_weight_profiles=provider.preset_weight_profiles(),
    )
    cases = [_case(work, key, doc, spec, provider, overlays) for key, doc in designs().items()]
    for i, case in enumerate(cases):
      case["changes"] = _changes(cases[i - 1]["inventory"], case["inventory"]) if i else []
  fresh = all(len({c[k] for c in cases}) == len(EXPECTATIONS) for k in ("input_digest", "derivation_digest"))
  return {
    "kind": "texsys-native-eco", "schema_version": 1, "task": TASK.name, "mode": "full",
    "baseline_source": BASELINE.relative_to(ROOT).as_posix(),
    "upgrade_source": (SOURCE / DESIGN).relative_to(ROOT).as_posix(),
    "provenance": provenance, "cases": cases, "distinct_derivations": fresh, "coverage": _coverage(cases),
    "matches_expected": fresh and all(c["matches_expected"] for c in cases),
  }


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  output = parser.parse_args(argv).output
  try:
    result = run_experiment()
  except Exception as error:
    result = {"kind": "texsys-native-eco", "schema_version": 1, "task": TASK.name, "cases": [],
              "matches_expected": False, "error": f"{type(error).__name__}: {error}"}
    print(result["error"], file=sys.stderr)
  write_json(output, result)
  for case in result["cases"]:
    print(case["id"], case["verdict"], case["input_digest"], "OK" if case["matches_expected"] else "MISMATCH")
  return 2 if "error" in result else 0 if result["matches_expected"] else 1


if __name__ == "__main__":
  raise SystemExit(main())
