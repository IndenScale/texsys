"""从锁定的管段、几何、端口与 BOM 独立复核支承路径。"""

import math
from pathlib import Path

from texsys.evidence import canonical_digest, file_digest
from texsys.geometry import native_geometry_issues
from texsys.locked_assets import locked_module
from texsys.pdk import load_pdk_module
from texsys.project import ProjectError
from texsys.status import combine_statuses
from tools.row_beam import continuous

ROLES = ("hanger", "rod", "anchor", "host")
LINKS = [
  ("hanger.left_rod", "rod.bottom_clevis"),
  ("hanger.right_rod", "rod.bottom_clevis"),
  ("rod.top_anchor", "anchor.bracket_load"),
  ("anchor.concrete_embed", "host.anchor_host"),
]


def _need(ok, reason):
  if not ok:
    raise ValueError(reason)


def _valid(value):
  return type(value) in (int, float) and math.isfinite(value)


def _vector(values):
  _need(isinstance(values, list) and len(values) == 3 and all(map(_valid, values)), "invalid-local-vector")
  return values


def _positive(x):
  _need(_valid(x) and x > 0, "invalid-or-missing-physical-dimension")
  return x


def _top(geometry, position):
  """沿端口轴线定位横担实体。只识别这个族已声明的工程长方体。"""
  _need(geometry["representation"] == "engineering_brep", "nonengineering-hanger")
  hits = []
  for part in geometry["parts"]:
    _need(part["shape"] == "box", "unsupported-hanger-solid")
    o, d = _vector(part["origin_m"]), _vector(part["size_m"])
    _need(min(d) > 0, "degenerate-hanger-solid")
    if all(o[j] <= position[j] <= o[j] + d[j] for j in (0, 1)):
      hits.append((o[2] + d[2], part["id"]))
  _need(bool(hits), "no-hanger-solid-at-port-axis")
  top, part = max(hits)
  gap = position[2] - top
  return {
    "status": "pass" if abs(gap) <= 1e-9 else "fail",
    "part": part,
    "port_m": position,
    "solid_top_m": top,
    "signed_gap_mm": 1000 * gap,
    "scope": "nominal-axis-only",
  }


def _interfaces(models):
  points, normals, checks = {}, {}, {}
  for role, model in models.items():
    spec = model.specification
    frame = spec["frame"]
    _need(
      frame["up_axis"] == "Z" and frame["units"] == "m" and frame["origin"] == "module-minimum-corner",
      "unknown-asset-coordinates",
    )
    for port, data in spec["interfaces"].items():
      key = f"{role}.{port}"
      points[key] = _vector(data["position_m"])
      normal = _vector(data["normal"])
      _need(normal in ([0, 0, 1], [0, 0, -1]), "nonvertical-structural-interface")
      normals[key] = normal[2]
  for name in ("service_seat", "left_rod", "right_rod"):
    target = "hanger." + name
    checks[target] = _top(models["hanger"].engineering_geometry, points[target])
  for first, second in LINKS:
    checks[first + "→" + second] = {
      "status": "pass" if normals[first] == -normals[second] else "fail",
      "outward_z": [normals[first], normals[second]],
      "scope": "upright-normal-only",
    }
  # 上游吊杆、下游主体保持原安装姿态，分别检查锚栓是否存在同时满足两端的朝向。
  orientations = []
  for sign in (1, -1):
    if (
      normals["rod.top_anchor"] == -sign * normals["anchor.bracket_load"]
      and sign * normals["anchor.concrete_embed"] == -normals["host.anchor_host"]
    ):
      orientations.append(sign)
  checks["anchor.both_ends"] = {"status": "pass" if orientations else "fail", "allowed_z_signs": orientations}
  left, seat, right = (points["hanger." + key] for key in ("left_rod", "service_seat", "right_rod"))
  _need(
    left[1] == seat[1] == right[1]
    and left[2] == right[2]
    and left[0] < seat[0] < right[0]
    and math.isclose(seat[0] * 2, left[0] + right[0], abs_tol=1e-9, rel_tol=0),
    "not-a-centred-seat",
  )
  top, base = points["rod.top_anchor"], points["rod.bottom_clevis"]
  _need(top[:2] == base[:2] and top[2] > base[2], "nonvertical-rod")
  return checks, {"spacing_m": right[0] - left[0], "seat_to_rod_m": left[2] - seat[2], "rod_length_m": top[2] - base[2]}


def _loads(case, positions, length, water_n, masses, support, dim, rod_spec):
  """管托失效保持吊架自重。假设全部接口接通时分别追踪各级荷载，不用于实际签核。"""
  g = 9.80665
  nodes = case["stations"] = {}
  area = _positive(rod_spec["net_area_mm2"])
  capacity = 1000 * _positive(rod_spec["tensile_capacity_kn"])
  weights = [masses[k] * g for k in ("hanger", "rod", "anchor")]
  hanger, rod, anchor = weights
  for i, (pos, r) in enumerate(zip(positions, case["reactions_n"], strict=True)):
    ident = support[i]["id"]
    bottom = (r + hanger) / 2
    top = bottom + rod
    host = top + anchor
    nodes[ident] = {
      "station_m": pos * length,
      "fluid_to_shoe_n": r,
      "seat": "unavailable" if case["lost"] == i else "lifted" if i in case["lifted_indices"] else "available",
      "rod_bottom_each_n": bottom,
      "rod_top_each_n": top,
      "rod_nominal_mpa": top / area,
      "rod_reference_margin_each_n": capacity - top,
      "through_anchor_each_n": host,
      "crossbar_water_moment_nm": r * dim["spacing_m"] / 4,
    }
  peak = max(x["rod_top_each_n"] for x in nodes.values())
  case["peak_each_rod_n"] = peak
  case["critical_stations"] = [k for k, v in nodes.items() if math.isclose(v["rod_top_each_n"], peak, abs_tol=1e-8)]
  case["rod_reference_screen"] = "fail" if peak > capacity else "pass"
  dead = hanger + 2 * (rod + anchor)
  case["host_demand_n"] = math.fsum(2 * x["through_anchor_each_n"] for x in nodes.values())
  force = case["host_demand_n"] - (water_n + len(nodes) * dead)
  moment = math.fsum(2 * x["through_anchor_each_n"] * x["station_m"] for x in nodes.values())
  moment -= length * (water_n / 2 + math.fsum(positions) * dead)
  if not math.isfinite(force + moment) or abs(force) > 1e-6 or abs(moment) > 1e-5:
    raise ArithmeticError("host-load-transfer-imbalance")
  case["residuals"].update(host_force_n=force, host_moment_nm=moment)


def _evaluate(out, design, assembly, selection, roots):
  trial = assembly["support_trial"]
  plan = trial["continuity_test"]
  _need(
    plan["model"] == "constant-EI-free-ends-unilateral"
    and plan["action"] == "one-seat-unavailable"
    and plan["placement"] == "centred-upright-transverse"
    and plan["evidence_class"] == "synthetic"
    and isinstance(plan["basis"], str)
    and plan["basis"].strip(),
    "unbound-support-assumptions",
  )
  _need(not native_geometry_issues(design, ("pipe_segments_3d",)), "untrusted-pipe-geometry")
  _need(
    sorted(tuple(pair) for pair in assembly["trial_connections"]["support"]) == sorted(LINKS), "missing-support-link"
  )
  refs = {k: assembly["families"][k] for k in ROLES}
  models = {k: load_pdk_module(locked_module(roots, ref)) for k, ref in refs.items()}
  out["sources"] = {k: {"ref": refs[k], "version": v.version, "digests": v.digests} for k, v in models.items()}
  _need(all(selection["sources"][k] == v for k, v in out["sources"].items()), "stale-structural-family")
  _need(
    selection["input_digest"]
    == canonical_digest(
      {
        "design": design,
        "assembly": assembly,
        "sources": selection["sources"],
        "implementation": file_digest(Path(__file__).with_name("aidc_families.py")),
      }
    ),
    "stale-assembly",
  )
  (segment,) = [s for s in design["pipe_segments_3d"] if s["id"] == trial["segment_id"]]
  net = design["hydraulic_network"]
  (pipe,) = [p for p in net["pipes"] if p["id"] == trial["network_pipe_id"]]
  a, b = _vector(segment["p0_m"]), _vector(segment["p1_m"])
  _need(a[2] == b[2], "nonhorizontal-pipe")
  length = _positive(math.dist(a, b))
  density = _positive(net["fluid"]["density_kg_m3"])
  bore = _positive(pipe["diameter_mm"]) / 1000
  radius = _positive(segment["outer_radius_m"])
  _need(bore < 2 * radius and length <= _positive(pipe["length_m"]), "outside-bound-pipe")
  water = density * math.pi * (bore / 2) ** 2 * length
  positions = trial["support_fractions"]
  _need(
    isinstance(positions, list) and 2 <= len(positions) <= 9 and all(map(_valid, positions)), "unsupported-station-list"
  )
  masses = {
    r: _positive(models[r].simulation["tiers"]["L0_planning"]["metrics"]["unit_mass_kg"])
    for r in ("rod", "hanger", "anchor")
  }
  support = selection["geometry"]["support"]
  reference = support["support_reactions"]
  _need(
    len(reference) == len(positions)
    and support["segment_id"] == segment["id"]
    and support["network_pipe_id"] == pipe["id"]
    and math.isclose(support["fluid_mass_kg"], water)
    and support["modeled_length_m"] == length,
    "assembled-pipe-mismatch",
  )
  for role in masses:
    (item,) = [v for v in selection["bom"] if v["role"] == role]
    _need(
      item["quantity"] == len(positions) * (1 if role == "hanger" else 2) and item["ref"] == refs[role],
      "support-bom-mismatch:" + role,
    )
  checks, dim = _interfaces(models)
  out["interfaces"] = checks
  out["parameters"] = {
    "length_m": length,
    "bore_m": bore,
    "density_kg_m3": density,
    "fluid_mass_kg": water,
    "unit_masses_kg": masses,
    "gravity_m_s2": 9.80665,
    "trial": trial,
    **dim,
    "rod": models["rod"].specification["properties"],
  }
  out["locations"] = {}
  for i, pos in enumerate(positions):
    point = [u + pos * (v - u) for u, v in zip(a, b, strict=True)]
    ident = f"{segment['id']}-H{i + 1}"
    _need(reference[i]["id"] == ident and reference[i]["position_m"] == point, "stale-support-placement")
    left, right = positions[max(i - 1, 0)], positions[min(i + 1, len(positions) - 1)]
    rod_n = ((water * (right - left) / 2 + masses["hanger"]) / 2 + masses["rod"]) * 9.80665
    _need(math.isclose(rod_n, reference[i]["per_rod_top_n"], abs_tol=1e-9, rel_tol=1e-12), "stale-simple-span-reaction")
    z = point[2] - radius
    dx, dy = -(b[1] - a[1]) / length, (b[0] - a[0]) / length
    out["locations"][ident] = {
      "seat_m": [*point[:2], z],
      "rod_tops_m": [
        [point[0] + h * dx, point[1] + h * dy, z + dim["seat_to_rod_m"] + dim["rod_length_m"]]
        for h in (-dim["spacing_m"] / 2, dim["spacing_m"] / 2)
      ],
    }
  statuses = [v["status"] for v in checks.values()]
  cases = out["cases"] = {}
  for lost in [None, *range(len(positions))]:
    name = "intact" if lost is None else "seat-out:" + reference[lost]["id"]
    case = cases[name] = continuous(positions, length, water * 9.80665, lost)
    statuses.append(case["status"])
    if case["status"] == "pass":
      _loads(case, positions, length, water * 9.80665, masses, reference, dim, out["parameters"]["rod"])
      statuses.append(case["rod_reference_screen"])
  out["simple_span_peak_each_rod_n"] = max(v["per_rod_top_n"] for v in reference)
  out["status"] = combine_statuses([*statuses, "indeterminate"])


def support_review(design, assembly, selection, roots):
  out = {
    "schema_version": 1,
    "evidence_class": "synthetic",
    "engineering_release": False,
    "assembly_basis": "hypothetical-connected-load-path",
    "host_capacity": "indeterminate",
    "missing": [
      "dry-pipe-and-insulation-mass",
      "fittings-and-end-conditions",
      "real-flexural-stiffness-and-joints",
      "crossbar-and-shoe-strength",
      "lateral-and-transient-loads",
      "anchor-group-and-slab-resistance",
      "as-built-soffit-and-datum",
    ],
  }
  try:
    out["design_digest"] = canonical_digest(design)
    _evaluate(out, design, assembly, selection, roots)
  except (KeyError, TypeError, ValueError, IndexError) as exc:
    out.update(reason=str(exc), status="indeterminate")
  except (ProjectError, ArithmeticError, OSError, RuntimeError) as exc:
    out.update(reason=str(exc), status="error")
  try:
    out["input_digest"] = canonical_digest(
      {
        "design": design,
        "assembly": assembly,
        "selection": selection,
        "modules": out.get("sources"),
        "implementation": [file_digest(Path(__file__)), file_digest(Path(continuous.__code__.co_filename))],
      }
    )
  except (ValueError, TypeError, OSError) as exc:
    out.update(status="error", reason=str(exc), input_digest=None)
  return out
