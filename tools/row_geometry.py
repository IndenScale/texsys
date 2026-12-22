"""液冷机柜列的几何反注。仅核对有来源的截面与已放置直段，试配结果与项目结论分列。"""

from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path
import runpy

from texsys.asset_tiers import evaluate_tolerance_chain
from texsys.geometry import native_geometry_issues
from texsys.evidence import canonical_digest, file_digest
from texsys.locked_assets import locked_module
from texsys.pdk import load_pdk_module
from texsys.project import ProjectError
from texsys.status import combine_statuses
from tools.aidc_families import _ac_trial, _support_trial


def _require(ok: bool, message: str) -> None:
  if not ok:
    raise ValueError(message)


def _number(x, name: str, *, zero=False) -> float:
  _require(type(x) in (int, float) and math.isfinite(x) and (x >= 0 if zero else x > 0), name)
  return float(x)


def _index(items: list[dict]) -> dict:
  by_id = {row["id"]: row for row in items}
  _require(len(by_id) == len(items) and all(isinstance(k, str) and k.strip() for k in by_id), "duplicate-or-blank-id")
  return by_id


def _axis(segment: dict) -> int:
  p, q = segment["p0_m"], segment["p1_m"]
  _require(
    len(p) == len(q) == 3 and all(type(x) in (int, float) and math.isfinite(x) for x in [*p, *q]), "invalid-centreline"
  )
  axes = [i for i in range(3) if p[i] != q[i]]
  _require(len(axes) == 1, "only-nonzero-orthogonal-segments-supported")
  return axes[0]


def _clearance(segment: dict, radius: float, box: dict) -> float:
  """有限长平端圆柱与轴对齐实体净距。轴向区间间距与截面圆至矩形距离正交。"""
  k = _axis(segment)
  p, q = segment["p0_m"], segment["p1_m"]
  lower = box["origin_m"]
  upper = [a + _number(d, "box-size") for a, d in zip(lower, box["size_m"], strict=True)]
  _require(len(upper) == 3 and not box.get("rotation_deg") and not box.get("yaw_deg"), "unsupported-box-pose")
  gaps = [max(0.0, min(p[i], q[i]) - upper[i], lower[i] - max(p[i], q[i])) for i in range(3)]
  axial = gaps.pop(k)
  return math.hypot(axial, max(0.0, math.hypot(*gaps) - radius))


def _darcy(re: float, relative_roughness: float) -> float:
  """独立以 1/sqrt(f) 二分复核，不复用主求解器的定点迭代。"""
  _require(re > 0 and 0 <= relative_roughness < 1, "friction-input-out-of-range")
  if re <= 2300:
    return 64 / re
  _require(re >= 4000, "transitional-reynolds")
  lo, hi = 0.0, 100.0
  for _ in range(64):
    x = (lo + hi) / 2
    if x + 2 * math.log10(relative_roughness / 3.7 + 2.51 * x / re) > 0:
      hi = x
    else:
      lo = x
  return ((lo + hi) / 2) ** -2


def _solver_file(roots: dict) -> Path:
  if "domain-rc" not in roots:
    raise ProjectError("PDK-NOT-LOCKED: domain-rc")
  path = roots["domain-rc"] / "src/texsys_domain_rc/network_solvers.py"
  if path.resolve() != path or not path.is_file():
    raise ProjectError("geometry-hydraulic-solver-missing-or-linked")
  return path


def _segment(segment: dict, pipe: dict, fluid: dict, solved: dict, boxes: list[dict], geometry: dict) -> dict:
  _require(not pipe.get("closed") and pipe.get("kv_m3_h_bar") is None, "header-valve-outside-reference")
  _require((pipe["from_node"], pipe["to_node"]) == (solved["from_node"], solved["to_node"]), "wrong-pipe-endpoints")
  length = _number(math.dist(segment["p0_m"], segment["p1_m"]), "length")
  full = _number(pipe["length_m"], "network-length")
  diameter = _number(pipe["diameter_mm"], "bore") / 1000
  radius = _number(segment["outer_radius_m"], "outer-radius")
  density = _number(fluid["density_kg_m3"], "density")
  mu = _number(fluid["viscosity_pa_s"], "viscosity")
  flow = _number(abs(solved["flow_lpm"]), "no-reference-flow") / 60000
  area = math.pi * diameter**2 / 4
  velocity = flow / area
  reynolds = density * velocity * diameter / mu
  if "roughness_mm" in pipe:
    roughness = pipe["roughness_mm"]
    source = f"hydraulic_network.pipes[{pipe['id']}].roughness_mm"
  else:
    reference = geometry["solver_reference"]
    _require(reference["state"] == "assumed" and bool(reference["source"]), "missing-roughness-source")
    roughness, source = reference["roughness_mm"], reference["source"]
  f = _darcy(reynolds, _number(roughness, "roughness", zero=True) / (1000 * diameter))
  dynamic_pa = density * velocity**2 / 2
  gradient = f * dynamic_pa / diameter
  minor_pa = _number(pipe["k_minor"], "minor-k", zero=True) * dynamic_pa
  reference_pa = gradient * full + minor_pa
  clearances = {box["id"]: _clearance(segment, radius, box) for box in boxes}
  return {
    "segment_id": segment["id"],
    "network_pipe_id": pipe["id"],
    "endpoints_m": [segment["p0_m"], segment["p1_m"]],
    "length_m": length,
    "network_length_m": full,
    "unmodeled_length_m": full - length,
    "inner_diameter_m": diameter,
    "outer_envelope_radius_m": radius,
    "radial_budget_mm": 1000 * (radius - diameter / 2),
    "fluid_kind": fluid["kind"],
    "volume_m3": area * length,
    "fluid_mass_kg": density * area * length,
    "outer_envelope_lateral_area_m2": 2 * math.pi * radius * length,
    "clearances_m": clearances,
    "closest_box": min(clearances, key=clearances.get),
    "minimum_box_clearance_m": min(clearances.values()),
    "flow_lpm": solved["flow_lpm"],
    "velocity_m_s": velocity,
    "reynolds": reynolds,
    "darcy_f": f,
    "roughness_mm": roughness,
    "roughness_source": source,
    "modeled_straight_loss_pa": gradient * length,
    "unmodeled_straight_loss_pa": gradient * (full - length) if full >= length else None,
    "unallocated_minor_loss_pa": minor_pa,
    "reconstructed_network_dp_pa": reference_pa,
    "solver_dp_pa": solved["dp_kpa"] * 1000,
    "dp_residual_pa": reference_pa - solved["dp_kpa"] * 1000,
    "elbows_on_straight": 0,
    "unlocated_elbows": None,
    "flanges": None,
    "wall_mass_kg": None,
  }


def _hose(design: dict, mappings: dict, trial: dict, models: dict) -> dict:
  rack = _index(design["racks"])[trial["rack"]]
  place = _index(design["placements"])[rack["placement_id"]]
  port = models["rack"].specification["interfaces"][trial["port"]]
  _require(port["normal"] == [0, 1, 0] and place["category"] == "rack", "unsupported-hose-port")
  start = [x + y for x, y in zip(place["origin_m"], port["position_m"], strict=True)]
  pipes = _index(design["hydraulic_network"]["pipes"])
  terminal = pipes[rack["hydraulic_pipe_id"]]
  (header,) = [p for p in mappings if pipes[p]["to_node"] == terminal["from_node"]]
  seg = mappings[header]
  p, q = seg["p0_m"], seg["p1_m"]
  _require(_axis(seg) == 0 and min(p[0], q[0]) <= start[0] <= max(p[0], q[0]), "no-orthogonal-tap")
  end = [start[0], p[1], p[2]]
  dy, dz = end[1] - start[1], end[2] - start[2]
  hose = models["hose"]
  params = hose.simulation["thermal_params"]
  radius = _number(params["min_bend_radius_mm"], "min-radius") / 1000
  _require(min(dy, dz) >= radius, "insufficient-tangent-length")
  bore = _number(params["id_mm"], "hose-bore") / 1000
  outer = _number(params["od_mm"], "hose-od") / 1000
  _require(outer > bore and radius > outer / 2, "invalid-hose-section")
  arc = math.pi * radius / 2
  length = dy + dz - 2 * radius + arc
  ports = hose.specification["interfaces"]
  stock = math.dist(ports["hose_in"]["position_m"], ports["hose_out"]["position_m"])
  return {
    "scope": trial["basis"],
    "rack": rack["id"],
    "header": header,
    "terminal": terminal["id"],
    "port": trial["port"],
    "start_m": start,
    "end_m": end,
    "arc_center_m": [start[0], end[1] - radius, start[2] + radius],
    "tangent_lengths_m": [dy - radius, dz - radius],
    "arc_length_m": arc,
    "bend_radius_m": radius,
    "bend_angle_deg": 90,
    "bend_count": 1,
    "developed_length_m": length,
    "stock_port_pitch_m": stock,
    "pitch_minus_developed_m": stock - length,
    "fluid_volume_m3": math.pi * bore**2 * length / 4,
    "fluid_mass_kg": math.pi * bore**2 * length / 4 * design["hydraulic_network"]["fluid"]["density_kg_m3"],
    "minimum_inside_radius_m": radius - outer / 2,
    "bend_k": None,
    "status": "indeterminate",
    "missing": ["fitting-takeoff", "hose-cut-and-slack", "bend-loss", "tap-and-reducer"],
  }


def _fit_trial(models: dict, count: int, step_mm: float) -> dict:
  """型材和搭接副具有不同基准。分别核算，不把夹紧余量借给母排对中。"""
  step_mm = _number(step_mm, "invalid-stack-up-test-step")
  rows = []
  for role, qty in (("ac_busbar", count), ("joint", (count - 1) * 3)):
    if not qty:
      continue
    profile = models[role].engineering_geometry
    _require(profile and profile.get("representation") == "engineering_brep", f"{role}-geometry-not-engineering")
    chains = profile.get("tolerances")
    _require(isinstance(chains, list) and bool(chains), f"{role}-missing-assembly-chain")
    for chain in chains:
      normal = evaluate_tolerance_chain(chain)
      record = {"role": role, "quantity": qty, "basis": chain, "basis_digest": canonical_digest(chain),
                "normal": normal, "status": normal["status"], "probes": {}}
      rows.append(record)
      if normal["status"] != "pass":
        continue
      if normal["gap_lower_margin_mm"] is None or normal["gap_upper_margin_mm"] is None:
        record.update(status="indeterminate", reason="missing-two-sided-installed-gap")
        continue
      for side, bound in (("plus", "upper"), ("minus", "lower")):
        margins = {"compensation": normal[f"compensation_margin_{side}_mm"], "gap": normal[f"gap_{bound}_margin_mm"]}
        capacity = max(0.0, min(margins.values()))
        probe = record["probes"][side] = {
          "remaining_mm": capacity, "limiting": [k for k, m in margins.items() if math.isclose(m, capacity, abs_tol=1e-9)]
        }
        for name, change in (("limit", capacity), ("outside", capacity + step_mm)):
          trial = deepcopy(chain)
          trial["contributors"].append({"name": "synthetic-installation-shift", "nominal_mm": 0.0,
                                        "plus_mm": change if side == "plus" else 0.0,
                                        "minus_mm": change if side == "minus" else 0.0, "category": "synthetic"})
          probe[name] = {"shift_mm": change, "digest": canonical_digest(trial), "evaluation": evaluate_tolerance_chain(trial)}
        if probe["limit"]["evaluation"]["status"] != "pass" or probe["outside"]["evaluation"]["status"] != "fail":
          record.update(status="error", reason="inconsistent-tolerance-boundary")
  return {"scope": "ac-trial-component-local-only", "status": combine_statuses(r["status"] for r in rows),
          "step_mm": step_mm, "chains": rows, "installed_alignment": "indeterminate",
          "missing": ["common-datum-survey", "mounting-positions", "operating-thermal-displacement", "clamp-pressure"]}


def _joints(design: dict, assembly: dict, models: dict, count: int) -> dict:
  power = sum(r["power_kw"] for r in design["racks"])
  pump = models["cdu"].liberty.operating_envelope["dual_pump_max_kw"]
  ac = _ac_trial(models, {**assembly["ac_trial"], "series_busbar_modules": count}, power, pump)
  joint = models["joint"]
  contact = joint.simulation["electrical"]
  _require(contact["voltage_kv"] * 1000 == ac["line_voltage_v"], "joint-voltage-mismatch")
  (fastener,) = [item for item in joint.simulation["ancillaries"] if item["role"] == "fastener"]
  per_phase = count - 1
  r = per_phase * _number(contact["contact_resistance_uohm"], "contact-resistance") * 1e-6
  loss = 3 * ac["line_current_a"] ** 2 * r / 1000
  return {
    "status": "indeterminate",
    "ac_only": True,
    "modules": count,
    "joints_total": 3 * per_phase,
    "fasteners_total": 3 * per_phase * fastener["physical_params"]["count"],
    "minimum_bar_path_m": ac["busbar_minimum_conductor_length_m"],
    "bar_mass_kg": ac["busbar_total_mass_kg"],
    "joint_mass_kg": 3 * per_phase * joint.specification["mass_kg"],
    "bar_r_per_phase_ohm": ac["per_phase_minimum_r_ohm"],
    "contact_r_per_phase_ohm": r,
    "contact_loss_kw": loss,
    "current_a": ac["line_current_a"],
    "combined_loss_kw": ac["busbar_loss_kw"] + loss,
    "minimum_ups_output_kw": ac["ups_output_kw"] + loss,
    "missing": ["dc-conductor-route", "verified-ac-contact-pressure-and-temperature", "bolt-tool-sweep"],
  }


def _layers(data: dict, model) -> dict:
  profile = model.engineering_geometry
  _require(profile["representation"] == "engineering_brep", "geometry-not-engineering-brep")
  layers = profile["layers"]
  _require(bool(layers), "missing-insulation-layers")
  minimum_radius = data["inner_diameter_m"] / 2
  quantities = []
  for layer in layers:
    thick = _number(layer["thickness_mm"], "layer-thickness") / 1000
    volume = math.pi * ((minimum_radius + thick) ** 2 - minimum_radius**2) * data["length_m"]
    quantities.append(
      {
        "role": layer["role"],
        "material": layer["material"],
        "thickness_mm": layer["thickness_mm"],
        "minimum_volume_m3": volume,
      }
    )
    minimum_radius += thick
  available = data["outer_envelope_radius_m"] - minimum_radius
  return {
    "layers": quantities,
    "minimum_radius_excluding_wall_m": minimum_radius,
    "max_remaining_radial_space_mm": 1000 * available,
    "status": "fail" if available <= 0 else "indeterminate",
    "applied": False,
    "reason": "trial-layers-cannot-fit-even-without-wall" if available <= 0 else "wall-and-applicability-unknown",
  }


def _length_trial(
  design: dict, assembly: dict, geometry: dict, models: dict, roots: dict, hyd: dict, boxes: list
) -> dict:
  """仅移动一个端点。未建模长度不随改动消失，重新联立解网。"""
  variant = deepcopy(design)
  binding = assembly["support_trial"]
  segment = _index(variant["pipe_segments_3d"])[binding["segment_id"]]
  net = variant["hydraulic_network"]
  pipe = _index(net["pipes"])[binding["network_pipe_id"]]
  factor = _number(geometry["sensitivity"]["length_factor"], "length-factor")
  _require(factor > 1, "trial-must-extend-straight")
  p, q = segment["p0_m"], segment["p1_m"]
  original_length = math.dist(p, q)
  segment["p0_m"] = [b + (a - b) * factor for a, b in zip(p, q, strict=True)]
  pipe["length_m"] += math.dist(segment["p0_m"], q) - original_length
  # 项目裁判退出后会清理模块缓存。只执行已校验锁内文件，忽略同名缓存和搜索路径。
  path = _solver_file(roots)
  solver = runpy.run_path(str(path)).get("solve_hydraulic_network")
  if not callable(solver):
    raise ProjectError("geometry-hydraulic-solver-missing-entrypoint")
  trial = solver(net["nodes"], net["pipes"], net["pumps"], net["fluid"])
  if not trial["converged"]:
    return {"status": "indeterminate", "reason": "trial-nonconvergence"}
  measure = _segment(segment, pipe, net["fluid"], trial["pipes"][pipe["id"]], boxes, geometry)
  delta = {key: item["flow_lpm"] - hyd["pipes"][key]["flow_lpm"] for key, item in trial["pipes"].items()}
  support = _support_trial(variant, binding, models)
  return {
    "status": "pass" if abs(measure["dp_residual_pa"]) <= 0.15 else "fail",
    "scope": "numerical sensitivity only",
    "solver_digest": file_digest(path),
    "network_digest": canonical_digest(net),
    "solution_digest": canonical_digest(trial),
    "mutated_design_digest": canonical_digest(variant),
    "changed_endpoint_m": segment["p0_m"],
    "segment": measure,
    "flow_delta_lpm": delta,
    "max_mass_residual_kg_s": trial["max_mass_residual_kg_s"],
    "max_head_residual_pa": trial["max_head_residual_pa"],
    "known_gravity_n": support["known_gravity_n"],
    "max_span_m": support["max_span_m"],
    "max_rod_load_lower_bound_n": support["max_rod_load_lower_bound_n"],
    "changed_bom_length_m": measure["length_m"] - original_length,
  }


def evaluate_row_geometry(
  design: dict, roots: dict[str, Path], assembly: dict, verification: dict, geometry: dict
) -> dict:
  """仅接受相同设计、同一份求解记录和该工程已校验的锁根目录。"""
  result = {
    "schema_version": 1,
    "kind": "aidc-row-geometry",
    "sources": {},
    "segments": {},
    "checks": [],
    "bom": [],
    "perturbations": {},
  }

  def check(rule, target, status, reason, **values):
    result["checks"].append({"rule": rule, "target": target, "status": status, "reason": reason, **values})

  try:
    _require(geometry["schema_version"] == 1, "geometry-schema")
    if issues := native_geometry_issues(design):
      result["checks"].extend(issues)
      raise ValueError("untrusted-native-geometry")
    if verification.get("status") == "error":
      raise RuntimeError("base-verification-error")
    path = _solver_file(roots)
    identity = canonical_digest(design)
    upstream = verification["derivation_manifest"]["upstream_digests"]
    hyd = verification["domain_results"]["hydraulic_network"]
    _require(identity == verification["design_digest"] == upstream["design"], "stale-design")
    _require(canonical_digest(hyd) == upstream["hydraulics"], "stale-hydraulic-solution")
    _require(hyd["converged"] is True and bool(hyd["pipes"]), "hydraulics-not-converged")
    refs = {
      role: assembly["families"][role] for role in ("primary", "hose", "hanger", "rod", "anchor", "ac_busbar", "ups")
    }
    refs.update(
      rack=design["pdk_refs"]["rack"], cdu=design["pdk_refs"]["cdu"], joint=geometry["trial_lap_joint"]["ref"]
    )
    models = {k: load_pdk_module(locked_module(roots, v)) for k, v in refs.items()}
    result["sources"] = {k: {"ref": refs[k], "version": m.version, "digests": m.digests} for k, m in models.items()}
    result["sources"]["solver"] = {
      "ref": "domain-rc/src/texsys_domain_rc/network_solvers.py",
      "digest": file_digest(path),
    }
    result["hydraulic_digest"] = upstream["hydraulics"]
    positions = _index(design["pipe_segments_3d"])
    pipes = _index(design["hydraulic_network"]["pipes"])
    boxes = design["placements"] + design["obstacles"]
    _require(bool(boxes) and bool(_index(boxes)), "missing-clearance-objects")
    required = _number(design["min_3d_clearance_m"], "clearance", zero=True)
    layers = geometry["trial_insulation"]
    _require(layers["role"] == "primary" and bool(layers["basis"]), "unsupported-insulation-trial")
    support = assembly["support_trial"]
    mappings = {}
    for binding in [support, *geometry["extra_bindings"]]:
      sid, pid = binding["segment_id"], binding["network_pipe_id"]
      _require(sid not in result["segments"] and pid not in mappings, "duplicate-mapping")
      segment = mappings[pid] = positions[sid]
      data = _segment(segment, pipes[pid], design["hydraulic_network"]["fluid"], hyd["pipes"][pid], boxes, geometry)
      result["segments"][sid] = data
      delta = data["unmodeled_length_m"]
      check(
        "GEO-LENGTH",
        sid,
        "fail" if delta < -1e-9 else "indeterminate" if delta > 1e-9 else "pass",
        "network-minus-modeled-straight",
        delta_m=delta,
        pipe_id=pid,
      )
      check(
        "GEO-SECTION",
        sid,
        "fail" if data["radial_budget_mm"] <= 0 else "indeterminate",
        "missing-wall-jacket-tolerances-and-dry-mass",
        available_mm=data["radial_budget_mm"],
      )
      check(
        "GEO-CLEARANCE",
        sid,
        "pass" if data["minimum_box_clearance_m"] >= required and data["minimum_box_clearance_m"] > 0 else "fail",
        "axis-aligned-envelope-only",
        closest=data["closest_box"],
        actual_m=data["minimum_box_clearance_m"],
        limit_m=required,
      )
      check(
        "GEO-DP",
        sid,
        "pass" if abs(data["dp_residual_pa"]) <= 0.15 else "fail",
        "independent-darcy-pressure-reconstruction",
        residual_pa=data["dp_residual_pa"],
        tolerance_pa=0.15,
      )
      data["insulation_trial"] = _layers(data, models[layers["role"]])
      result["bom"].append(
        {
          "id": sid,
          "unit": "m",
          "quantity": data["length_m"],
          "material": None,
          "scope": "modeled-straight-only",
          "fluid_kg": data["fluid_mass_kg"],
        }
      )
    for sid in sorted(positions.keys() - result["segments"].keys()):
      check("GEO-BINDING", sid, "indeterminate", "unbound-physical-segment")
    for pid in sorted(pipes.keys() - mappings.keys()):
      check("GEO-ROUTE", pid, "indeterminate", "network-pipe-without-centerline")
    check("GEO-FITTINGS", "hydraulic_network", "indeterminate", "minor-k-unallocated-to-elbows-flanges-and-valves")
    result["hose_trial"] = _hose(design, mappings, geometry["trial_hose"], models)
    check("GEO-HOSE", geometry["trial_hose"]["rack"], "indeterminate", "missing-end-fittings-and-bend-k")
    ac_count = assembly["ac_trial"]["series_busbar_modules"]
    joints = result["ac_trial"] = _joints(design, assembly, models, ac_count)
    fits = joints["tolerance_trial"] = _fit_trial(models, ac_count, geometry["sensitivity"]["stackup_step_mm"])
    for row in fits["chains"]:
      check("GEO-TOLERANCE", f"{row['role']}:{row['normal']['chain_id']}", row["status"],
            row.get("reason") or row["normal"].get("reason") or "local-component-only")
    check("GEO-ALIGNMENT", "ac-trial", fits["installed_alignment"], "missing-common-installation-datum")
    result["bom"].extend(
      [
        {
          "id": "ac-lap-joint",
          "unit": "count",
          "quantity": joints["joints_total"],
          "scope": "ac-trial-only",
          "ref": refs["joint"],
          "mass_kg": joints["joint_mass_kg"],
        },
        {"id": "ac-fastener", "unit": "count", "quantity": joints["fasteners_total"], "scope": "included-in-joint"},
      ]
    )
    check("GEO-DC", "electrical_network", "indeterminate", "ac-trial-cannot-confirm-dc-route-and-contact-loss")
    result["support"] = _support_trial(design, support, models)
    check("GEO-SUPPORT", support["segment_id"], "indeterminate", "dry-mass-anchor-layout-and-host-capacity-required")
    perturb = result["perturbations"]
    extra = perturb["one_more_ac_module"] = _joints(design, assembly, models, ac_count + 1)
    extra["tolerance_trial"] = _fit_trial(models, ac_count + 1, geometry["sensitivity"]["stackup_step_mm"])
    points = support["support_fractions"]
    if len(points) > 2:
      perturb["first_internal_support_removed"] = _support_trial(
        design, {**support, "support_fractions": [points[0], *points[2:]]}, models
      )
    perturb["longer_header"] = _length_trial(design, assembly, geometry, models, roots, hyd, boxes)
    check(
      "GEO-RECOMPUTE", support["segment_id"], perturb["longer_header"]["status"], "sensitivity-pressure-reconstruction"
    )
  except (ProjectError, OSError, RuntimeError, ImportError, SyntaxError) as exc:
    check("GEO-EXECUTION", "geometry", "error", str(exc))
  except (KeyError, ValueError, TypeError, IndexError) as exc:
    check("GEO-INPUT", "geometry", "indeterminate", str(exc))
  try:
    result["input_digest"] = canonical_digest(
      {
        "design": design,
        "assembly": assembly,
        "geometry": geometry,
        "verification": verification.get("design_digest"),
        "hydraulic_digest": result.get("hydraulic_digest"),
        "sources": result["sources"],
        "implementation": file_digest(Path(__file__)),
        "tolerance_tool": file_digest(Path(evaluate_tolerance_chain.__code__.co_filename)),
        "assembly_tool": file_digest(Path(__file__).with_name("aidc_families.py")),
      }
    )
  except (TypeError, ValueError):
    result["input_digest"] = None
    check("GEO-DIGEST", "geometry", "error", "inputs-must-be-finite-json")
  result["status"] = combine_statuses(row["status"] for row in result["checks"])
  return result
