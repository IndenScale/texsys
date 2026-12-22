"""固定机位的可证伪替换筛查。只比较必要条件，不承诺可采购、可安装或可换型。"""

from __future__ import annotations

import math
from pathlib import Path

from texsys.geometry import native_geometry_issues
from texsys.evidence import canonical_digest, file_digest
from texsys.locked_assets import locked_module
from texsys.pdk import load_pdk_module
from texsys.status import combine_statuses


def _fit(position, model):
  bounds = model.specification.get("envelope_m")
  if not bounds or len(bounds) != 3 or any(not math.isfinite(t) or t <= 0 for t in bounds):
    return None
  return [a - b for a, b in zip(position["size_m"], bounds, strict=True)]


def _coupling(model, branches, minimum, existing, temp):
  """At least one branch has flow >= mean, regardless of the balancing policy."""
  props = model.specification["properties"]
  limit = props.get("max_flow_lpm", props.get("rated_flow_lpm"))
  result = {"family": props.get("coupler_family"), "limit_lpm": limit,
            "mates": props.get("qualified_mates"), "fitted_flow_lpm": existing}
  if props.get("legacy_concept"):
    return {**result, "status": "fail", "reason": "superseded-concept", "replacements": props["superseded_by"]}
  if limit is None or limit <= 0 or not math.isfinite(limit) or minimum is None or type(branches) is not int or branches < 1:
    return {**result, "status": "indeterminate", "reason": "incomplete-flow-or-rating"}
  result.update(minimum_branches=math.ceil(minimum / limit), minimum_total_lpm=minimum,
                flow_capacity_lpm=branches * limit, margin_lpm=branches * limit - minimum)
  if minimum > branches * limit:
    return {**result, "status": "fail", "reason": "insufficient-flow-even-with-perfect-balance"}
  if existing is None or existing <= 0:
    return {**result, "status": "indeterminate", "reason": "no-verified-flow"}
  if existing > branches * limit:
    return {**result, "status": "fail", "reason": "existing-test-flow-exceeds-rating"}
  # The current solved flow is only a comparison. A changed connector alters the hydraulic resistance.
  if model.liberty:
    result["equal_split_probe"] = model.liberty.evaluate(
      {"flow_lpm": existing / branches, "coolant_temp_c": temp}
    ).as_dict()
  return {**result, "status": "indeterminate", "reason": "need-physical-mates-and-per-port-balance"}


def review_candidates(design, evidence, roots, catalog):
  if evidence["design_digest"] != canonical_digest(design):
    return {"status": "indeterminate", "reason": "stale-design"}
  if issues := native_geometry_issues(design, ("placements",)):
    return {"status": combine_statuses(i["status"] for i in issues), "issues": issues, "reason": "untrusted-placement"}
  models = {}
  for role in ("rack", "cdu", "coupler"):
    refs = catalog[role]
    if not refs or len(set(refs)) != len(refs):
      return {"status": "indeterminate", "reason": "empty-or-duplicate-candidates", "role": role}
    models[role] = {r: load_pdk_module(locked_module(roots, r)) for r in refs}
  sources = {k: {"version": m.version, "digests": m.digests} for group in models.values() for k, m in group.items()}
  places = {p["id"]: p for p in design["placements"]}
  supply = evidence["domain_results"]["rack_supply"]
  site, fluid = design["site_conditions"], design["hydraulic_network"]["fluid"]
  racks = {}
  for rack in design["racks"]:
    rid = rack["id"]
    placed = places.get(rack.get("placement_id"))
    if not placed or placed["category"] != "rack":
      return {"status": "indeterminate", "reason": "missing-rack-placement", "target": rid}
    options = racks[rid] = {}
    for ref, m in models["rack"].items():
      fit = _fit(placed, m)
      failures = ["rack-outside-slot"] if fit and min(fit) < 0 else []
      rating, point, heat, minimum = None, None, None, None
      table = m.liberty
      if table:
        env = table.operating_envelope
        rating = env.get("nominal_rack_power_kw", env.get("rated_kw"))
        if rating is not None and rating < rack["power_kw"]:
          failures.append("insufficient-nominal-power")
        if table.axis_names in (("load_fraction", "tcs_supply_c"), ("load_fraction", "fws_supply_c")):
          temp = table.axis_names[1]
          point = table.invert_increasing_output("load_fraction", "total_power_kw", rack["power_kw"], {temp: site[temp]})
          if temp == "tcs_supply_c" and "liquid_heat_kw" in point.get("outputs", {}):
            heat = point["outputs"]["liquid_heat_kw"]
            multiplier = 60000 / (fluid["density_kg_m3"] * fluid["cp_kj_kg_k"] * rack["design_delta_t_k"])
            minimum = {k: heat[k] * multiplier for k in ("lower", "value", "upper")}
      existing = supply.get(rid, {}).get("delivered_lpm")
      couplers = {k: _coupling(mate, rack["branch_count"], minimum["value"] if minimum else None,
                               existing, site["tcs_supply_c"]) for k, mate in models["coupler"].items()}
      if all(c["status"] == "fail" for c in couplers.values()):
        failures.append("no-listed-connector-at-design-point")
      # Never convert a fit or a point on a calibrated table into equipment qualification.
      options[ref] = {
        "status": "fail" if failures else "indeterminate", "failed_conditions": failures,
        "slot_margin_m": fit, "nominal_kw": rating, "power_point": point, "liquid_heat_kw": heat,
        "flow_for_design_delta_lpm": minimum, "couplers": couplers,
        "pending": ["per-tray-distribution", "rack-pressure-curve-and-installed-valve", "continuous-duty-evidence"],
      }
  cdu_slots = {}
  for pos in design["placements"]:
    if pos["category"] != "cdu":
      continue
    group = cdu_slots[pos["id"]] = {}
    for ref, m in models["cdu"].items():
      fit = _fit(pos, m)
      group[ref] = {"slot_margin_m": fit, "status": "fail" if fit and min(fit) < 0 else "indeterminate",
                    "reason": "cdu-outside-slot" if fit and min(fit) < 0 else "missing-installed-operating-point"}
  # Within a slot one admissible alternative is enough. Across slots every requirement must be met.
  required = {slot: "fail" if all(c["status"] == "fail" for c in options.values()) else "indeterminate"
              for slot, options in [*racks.items(), *cdu_slots.items()]}
  return {"status": combine_statuses(required.values()), "scope": catalog["scope"], "by_slot": required,
          "rack": racks, "cdu": cdu_slots, "sources": sources,
          "input_digest": canonical_digest([catalog, design, evidence["domain_results"]["rack_supply"], sources,
                                              file_digest(Path(__file__))])}
