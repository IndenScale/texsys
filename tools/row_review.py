"""单排项目的独立复核。只消费本次设计、锁内模块与此次网络解。"""

from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path

from texsys.geometry import native_geometry_issues
from texsys.evidence import canonical_digest, file_digest
from texsys.locked_assets import locked_module
from texsys.pdk import load_pdk_module
from texsys.status import combine_statuses


def _reach(start: set, edges: list[tuple]) -> set:
  reached = set(start)
  while more := {b for a, b in edges if a in reached} - reached:
    reached.update(more)
  return reached


def single_outages(design, evidence, solve):
  """A cut disproves continuity. Reachability alone cannot prove source capacity or independence."""
  if canonical_digest(design) != evidence["design_digest"]:
    return {"status": "indeterminate", "reason": "stale-network"}
  elec, net = design["electrical_network"], design["hydraulic_network"]
  cuts = {}
  for lost in [*elec["sources"], *elec["branches"]]:
    sources = {p["bus_id"] for p in elec["sources"] if p != lost}
    links = [(b["from_bus"], b["to_bus"]) for b in elec["branches"] if b != lost and not b.get("open")]
    reachable = _reach(sources, links + [(b, a) for a, b in links])
    dropped = {p["id"]: p["p_kw"] for p in elec["loads"] if p["bus_id"] not in reachable}
    cuts[lost["id"]] = {"lost_loads_kw": dropped, "unserved_kw": sum(dropped.values()),
                        "status": "fail" if dropped else "indeterminate", "rule": "ROW-2N-CUT"}
  if issues := native_geometry_issues(design, ("placements",)):
    return {"status": combine_statuses([*(c["status"] for c in cuts.values()), *(i["status"] for i in issues)]),
            "issues": issues, "cuts": cuts, "reason": "untrusted-placement"}
  cdus = [p["id"] for p in design["placements"] if p["category"] == "cdu"]
  for lost in cdus:
    cuts[lost] = {"remaining_cdus": sorted(set(cdus) - {lost}), "rule": "ROW-NPLUS1-CUT",
                  "status": "fail" if len(cdus) == 1 else "indeterminate"}
  hyd = evidence["domain_results"]["hydraulic_network"]
  supply = evidence["domain_results"]["rack_supply"]
  if not hyd["converged"] or not hyd["pipes"] or not supply or any(
      s.get("delivered_lpm") is None or s.get("required_lpm") is None for s in supply.values()
  ):
    return {"status": combine_statuses(["indeterminate", *(c["status"] for c in cuts.values())]),
            "cuts": cuts, "hydraulics": "indeterminate", "reason": "missing-verified-base-flow"}
  for i, target in enumerate(net["pipes"]):
    if target.get("closed"):
      continue
    trial = deepcopy(net)
    trial["pipes"][i]["closed"] = True
    item = cuts[target["id"]] = {"rule": "ROW-PATH-CUT", "input_digest": canonical_digest(trial)}
    result = solve(trial["nodes"], trial["pipes"], trial["pumps"], trial["fluid"])
    item["solution"] = result
    if not result["converged"]:
      item.update(status="indeterminate", reason="outage-network-not-converged")
      continue
    if result["pipes"][target["id"]]["flow_lpm"] != 0:
      raise ArithmeticError("nonzero flow through isolated section")
    item["reverse_flow"] = [k for k, p in result["pipes"].items() if p["flow_lpm"] < 0]
    actual = {r: result["pipes"][s["pipe_id"]]["flow_lpm"] for r, s in supply.items()}
    item["rack_flows_lpm"] = actual
    item["margin_lpm"] = {r: q - supply[r]["required_lpm"] for r, q in actual.items()}
    item["affected_racks"] = [r for r, margin in item["margin_lpm"].items() if margin < 0]
    item["status"] = "fail" if item["affected_racks"] else "pass"
  return {"kind": "single-cut-review", "cuts": cuts, "status": combine_statuses(c["status"] for c in cuts.values()),
          "scope": "Installed DC and CDU cut sets. Pipe cuts check only steady minimum flow at fixed pressure.",
          "design_digest": canonical_digest(design), "solver_digest": file_digest(Path(solve.__code__.co_filename))}


def check_events(faults, design=None, verification=None, experiment=None):
  """Admit only a complete experiment derived from the supplied input and solver output."""
  if not faults.get("scenarios"):
    return {"status": "error" if faults.get("status") == "error" else "indeterminate", "reason": "missing-transients"}
  from tools.row_flow_reference import check_source
  try:
    check_source(faults, design, verification, experiment)
    return _check_events(faults)
  except KeyError as error:
    return {"status": "indeterminate", "reason": str(error)}
  except (ArithmeticError, ValueError, TypeError, IndexError) as error:
    return {"status": "error", "reason": str(error)}


def _recovery_sample(instant, step):
  """Return the first regular observation at or after a continuous return to service."""
  if instant is None:
    return None
  index = instant / step
  nearest = round(index)
  return (nearest if abs(nearest * step - instant) < 1e-10 else math.ceil(index)) * step


def _check_events(faults):
  from tools.row_flow_reference import audit_intervals
  controller = {k: v["value"] for k, v in faults["experiment"]["controller"].items() if isinstance(v, dict)}
  bindings = faults["bindings"]
  p = {k: v["value"] for k, v in faults["experiment"]["parameters"].items()}
  inlet, limit, capacity = bindings["supply_c"], p["return_limit"], p["rack_heat_capacity"]
  conductance = p["specific_heat"] * bindings["density_kg_l"] / 60
  cases = {}
  for case in faults["scenarios"]:
    ledger = audit_intervals(case, bindings, p, controller)
    crossings, matches = {}, []
    stable_since = {}
    grid_trip = case["mode"] in {
      "utility-outage", "ups-energy-shortage", "standby-start-failure", "utility-ups-inverter-trip",
    }
    for r in bindings["racks"]:
      rid = r["rack_id"]
      initial = inlet + r["liquid_kw"] / (conductance * r["flow_lpm"])
      temp, event, rule, sampled = initial, None, None, None
      peak = temp
      previous = 0.0
      restored = None
      min_connector_margin = math.inf
      max_temperature_error = max_heat_error = 0.0
      energy = dict.fromkeys(("it", "air", "liquid_input", "liquid_export"), 0.0)
      for interval in case["trace"]:
        a, b = interval["start_s"], interval["end_s"]
        if previous != a or a >= b:
          raise ArithmeticError("discontinuous timeline")
        previous = b
        row = interval["racks"][rid]
        heat, g = row["liquid_kw"], conductance * row["flow_lpm"]
        if g:
          eq = inlet + heat / g
          nxt = eq + (temp - eq) * math.exp(-(b - a) * g / capacity)
        else:
          nxt = temp + heat * (b - a) / capacity
        peak = max(peak, nxt)
        storage = (nxt - temp) * capacity
        for field, key in (("it_kw", "it"), ("air_kw", "air"), ("liquid_kw", "liquid_input")):
          energy[key] += row[field] * (b - a)
        energy["liquid_export"] += row["export_kj"]
        max_temperature_error = max(max_temperature_error, abs(nxt - row["return_c"]))
        max_heat_error = max(max_heat_error, abs(storage - row["storage_kj"]), abs(heat * (b - a) - storage - row["export_kj"]))
        min_connector_margin = min(min_connector_margin, row["connector_margin_lpm"])
        if event is None:
          if temp > limit:
            event, sampled, rule = a, a, "ROW-RETURN-TEMPERATURE"
          elif not row["it_kw"]:
            event, sampled, rule = a, a, "ROW-IT-CONTINUITY"
          elif row["flow_lpm"] > r["connector_ceiling_lpm"]:
            event, sampled, rule = a, a, "ROW-CONNECTOR-FLOW"
          elif case["control_history"] and case["control_history"]["hunting_at_s"].get(rid) == a:
            event, sampled, rule = a, a, "ROW-CONTROL-HUNTING"
          elif nxt > limit:
            elapsed = capacity / g * math.log((eq - temp) / (eq - limit)) if g else capacity * (limit - temp) / heat
            event, sampled, rule = a + elapsed, b, "ROW-RETURN-TEMPERATURE"
        # Recover the start of the final uninterrupted acceptable interval for every rack.
        # The constant-flow ODE is monotone between changes in the verified source/valve history.
        displaced = abs(row["flow_lpm"] - r["flow_lpm"]) > controller["recovery_band"] * r["flow_lpm"]
        available = (a >= p["clear"] or grid_trip) and row["it_kw"] and interval["control_on"] and interval["pump_kw"]
        if not available or displaced or nxt > limit or row["connector_margin_lpm"] < 0:
          restored = None
        elif restored is None:
          if temp <= limit:
            restored = a
          elif g > 0 and eq < limit:
            elapsed = capacity / g * math.log1p((temp - limit) / (limit - eq))
            if not 0 <= elapsed <= b - a + 1e-10:
              raise ArithmeticError("invalid-recovery-crossing:" + rid)
            restored = min(b, a + elapsed)
          else:
            raise ArithmeticError("unexplained-recovery:" + rid)
        temp = nxt
      energy["storage_change"] = capacity * (temp - initial)
      energy["residual"] = math.fsum((energy["it"], -energy["air"], -energy["liquid_export"], -energy["storage_change"]))
      if abs(energy["residual"]) > 1e-7:
        raise ArithmeticError("integrated-rack-heat:" + rid)
      stable_since[rid] = restored
      recorded = case["by_rack"].get(rid, {})
      ok = (previous == p["horizon"] and rule == recorded.get("rule") and sampled == recorded.get("at_s")
            and abs(case["min_connector_margin_lpm"][rid] - min_connector_margin) < 1e-7
            and max_temperature_error < 1e-7 and max_heat_error < 1e-7
            and abs(limit - peak - case["margin_by_rack_k"][rid]) < 1e-7)
      crossings[rid] = {"thermal_ledger_kj": energy,
                        "continuous_threshold_s": event, "first_sample_s": sampled, "rule": rule,
                        "min_connector_margin_lpm": min_connector_margin,
                        "temperature_residual_k": max_temperature_error, "energy_residual_kj": max_heat_error,
                        "peak_return_c": peak, "continuous_recovery_s": restored if event is not None else None,
                        "independent_recovery_sample_s": _recovery_sample(restored, p["sample"]) if event is not None else None,
                        "matches": ok}
      matches.append(ok)
    events = [v for v in crossings.values() if v["rule"]]
    threshold = max(stable_since.values()) if events and None not in stable_since.values() else None
    recovered = _recovery_sample(threshold, p["sample"])
    recovery_grids = []
    matches.append(recovered == case["recovered_at_s"])
    matches.append(abs(case["worst_margin_k"] - min(case["margin_by_rack_k"].values())) < 1e-7)
    # Sampling grids differ, the controller clock and the inserted depletion event do not.
    for grid in case["step_study"]:
      first_grid = []
      for rid, c in crossings.items():
        t = c["continuous_threshold_s"]
        if t is None:
          continue
        if c["rule"] == "ROW-RETURN-TEMPERATURE" and t > 0:
          t = (math.floor(t / grid["step_s"]) + 1) * grid["step_s"]
        first_grid.append({"at_s": t, "target": rid, "rule": c["rule"]})
      at = min((e["at_s"] for e in first_grid), default=None)
      matches.append(grid["first_violation"] == [e for e in first_grid if e["at_s"] == at])
      expected_recovery = _recovery_sample(threshold, grid["step_s"])
      if grid["recovered_at_s"] != expected_recovery:
        raise ArithmeticError(f"recovery-clock:{case['id']}:{grid['step_s']:g}")
      recovery_grids.append({"step_s": grid["step_s"], "recovered_at_s": expected_recovery})
    earliest = min((item["first_sample_s"] for item in events), default=None)
    first = [{"at_s": c["first_sample_s"], "target": rid, "rule": c["rule"]}
             for rid, c in crossings.items() if c["rule"] and c["first_sample_s"] == earliest]
    affected = sorted(rid for rid, c in crossings.items() if c["rule"])
    matches.append(case["affected_racks"] == affected and sorted(case["by_rack"]) == affected
                   and case["first_violation"] == first and case["status"] == ("fail" if affected else "pass"))
    cases[case["id"]] = {"racks": crossings, "recovery_sample_s": recovered, "ledger": ledger,
                         "continuous_recovery_s": threshold, "recovery_grids": recovery_grids,
                         "status": "pass" if all(matches) else "error"}
  return {"status": combine_statuses(c["status"] for c in cases.values()), "cases": cases,
          "scope": "Analytic reconstruction on synthetic intervals. Threshold times are not measured.",
          "source_digest": faults["digest"]}


def specialty_inputs(design, evidence, selection, roots):
  """Derive the loads and applicability for this design. Never import another project's fields."""
  if evidence["design_digest"] != canonical_digest(design):
    raise ValueError("stale specialty inputs")
  base = {"design_digest": evidence["design_digest"], "upstream_digest": canonical_digest(evidence["domain_results"]),
          "assembly_digest": selection["input_digest"], "code": file_digest(Path(__file__))}
  reports = []
  def record(rule, target, available, missing, reason):
    reports.append({"rule": rule, "target": target, "status": "indeterminate", "executed": False,
                    "load_case": available, "required": missing, "reason": reason,
                    "input_digest": canonical_digest([base, rule, target, available, missing])})

  source, = design["electrical_network"]["sources"]
  line, = design["electrical_network"]["branches"]
  branch = evidence["domain_results"]["electrical_network"]["branches"].get(line["id"], {})
  current = branch.get("current_a")
  dc = {"current_a": current, "r_ohm": line["r_ohm"], "ampacity_a": line.get("ampacity_a"),
        "conductor_and_contact_loss_kw": current**2 * line["r_ohm"] / 1000 if current is not None else None,
        "source_loss_kw": current**2 * source["r_thevenin_ohm"] / 1000 if current is not None else None,
        "bus_kind": next(b["kind"] for b in design["electrical_network"]["buses"] if b["id"] == line["from_bus"])}
  record("ROW-FEM-DC", line["id"], dc,
         ["正负极截面、中心距、材料与长度", "连接面电阻、冷却条件、支承跨度", "短路电流波形、保护时序与直流场求解"],
         "no-bound-dc-conductor-model" if dc["bus_kind"] == "dc" else "unsupported-bus-kind")
  family = selection["sources"]["coldplate"]
  plate = load_pdk_module(locked_module(roots, family["ref"]))
  if plate.digests != family["digests"]:
    raise ValueError("stale coldplate family")
  rated = plate.behavior["rated_q_w"]
  tim, = [a for a in plate.simulation["ancillaries"] if a["role"] == "thermal-interface"]
  for rack in design["racks"]:
    watts = rack["package_heat_w"]
    flow = evidence["domain_results"]["rack_supply"].get(rack["id"], {}).get("delivered_lpm")
    load = {"family": family, "package_heat_w": watts, "single_plate_rating_w": rated, "margin_w": rated - watts,
            "tim": tim, "rack_flow_lpm": flow, "rack_supply_c": design["site_conditions"]["tcs_supply_c"]}
    record("ROW-FEM-PLATE", rack["id"], load,
           ["逐包到板映射、芯片热流与铜底剖面", "压紧、接触热阻和批次材料", "板内实流、换热边界和容许结温应力"],
           "single-plate-heat-out-of-range" if watts > rated else "missing-chip-and-clamp-boundaries")
  air = {r["id"]: r["power_kw"] * (1 - r["liquid_cooling_fraction"]) for r in design["racks"]}
  record("ROW-CFD", design["frame"], {"air_kw": air, "site": design["site_conditions"],
                                     "placement_digest": canonical_digest(design["placements"])},
         ["机房封闭流体域、风道及泄漏口", "逐柜风机曲线、其他热源与送回风边界", "网格收敛、质量热量残差和测点"],
         "unbound-air-domain")
  return {"status": combine_statuses(x["status"] for x in reports), "inputs": base, "evaluations": reports}


def check_wetted_sources(design, assembly, selection, roots):
  """按一次和二次回路逐件核对接液字段。材料身份与冷却液相容性分开判定。"""
  from texsys_domain_rc.derived_pipeline import review_wetted_material
  required = {"secondary": {"cdu", "filter", "valve", "manifold", "coupler", "hose", "coldplate"},
              "primary": {"cdu", "primary", "rejector", "pump"}}
  report = {"status": "indeterminate", "engineering_release": False, "circuits": {}, "parts": {},
            "design_digest": canonical_digest(design), "assembly_digest": canonical_digest(assembly),
            "projection_digest": canonical_digest(selection["bom"]), "compatibility": "indeterminate",
            "scope": "Part-level reference specifications only. Fluid chemistry and full contact inventory absent."}
  if not selection["bom"]:
    return {**report, "reason": "missing-assembly-projection"}
  refs = {**assembly["families"], **{k: design.get("pdk_refs", {}).get(k) for k in ("valve", "cdu")}}
  for side, roles in required.items():
    path = assembly.get("trial_connections", {}).get(side, [])
    seen = {end.split(".")[0] for pair in path for end in pair}
    circuit = report["circuits"][side] = {"edges": path, "missing": sorted(roles - seen), "parts": sorted(seen)}
    for role in sorted(seen):
      if role in report["parts"]:
        continue
      projected = [v for v in selection["bom"] if v["role"] == role]
      ref = refs.get(role)
      if not projected or not ref:
        result = {"status": "indeterminate", "reason": "missing-part-or-reference"}
      elif len(projected) != 1 or projected[0]["ref"] != ref:
        result = {"status": "fail", "reason": "ambiguous-or-substituted-part"}
      else:
        source = load_pdk_module(locked_module(roots, ref))
        result = review_wetted_material(role, ref, source, projected[0].get("wetted_source"))
        if result["status"] == "pass" and result["value"] not in projected[0]["materials"]:
          result.update(status="fail", reason="material-missing-from-bom")
      report["parts"][role] = result
    verdicts = [report["parts"][role]["status"] for role in seen]
    if circuit["missing"]:
      verdicts.append("indeterminate")
    circuit["material_identity"] = combine_statuses(verdicts)
  report["material_identity"] = combine_statuses(v["material_identity"] for v in report["circuits"].values())
  report["status"] = combine_statuses((report["material_identity"], report["compatibility"]))
  return report
