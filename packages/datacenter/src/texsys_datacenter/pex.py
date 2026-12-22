"""PB-05: Full-Loop L2 -> L3/L4 Multi-Domain Parasitic Extraction & Back-Annotation (PEX)."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from texsys.evidence import finite_scalar
from texsys.status import combine_statuses

LVS_OPEN_ROUTE_CODE = "LVS-OPEN-ROUTE"

_DEFAULT_PG25_RHO = 1024.0
_DEFAULT_PG25_MU = 0.00165
_DEFAULT_ROUGHNESS_M = 0.000015
_GRAVITY = 9.80665
_CU_RHO_OHM_M = 1.724e-8
_CU_ALPHA_TEMP = 0.00393


class OpenRouteLvsError(ValueError):
  def __init__(self, message: str, *, net_id: str) -> None:
    super().__init__(message)
    self.code = LVS_OPEN_ROUTE_CODE
    self.net_id = net_id


@dataclass(frozen=True)
class HydraulicPexMetrics:
  net_id: str
  dn_mm: int
  inner_diameter_m: float
  total_length_m: float
  bend_90_count: int
  bend_45_count: int
  ubend_count: int
  reducer_count: int
  elevation_delta_m: float
  k_minor_total: float
  darcy_f: float
  velocity_m_s: float
  reynolds: float
  dp_friction_kpa: float
  dp_minor_kpa: float
  dp_static_kpa: float
  dp_total_kpa: float
  moc_wave_speed_m_s: float
  moc_reflection_period_s: float
  joukowsky_dp_kpa: float
  far_end_flow_ratio: float
  coldplate_chf_margin: float

  def as_dict(self) -> dict[str, Any]:
    return {
      "net_id": self.net_id,
      "discipline": "hydraulic",
      "dn_mm": self.dn_mm,
      "inner_diameter_m": round(self.inner_diameter_m, 4),
      "total_length_m": round(self.total_length_m, 4),
      "bend_90_count": self.bend_90_count,
      "bend_45_count": self.bend_45_count,
      "ubend_count": self.ubend_count,
      "reducer_count": self.reducer_count,
      "elevation_delta_m": round(self.elevation_delta_m, 4),
      "k_minor_total": round(self.k_minor_total, 4),
      "darcy_f": round(self.darcy_f, 5),
      "velocity_m_s": round(self.velocity_m_s, 4),
      "reynolds": round(self.reynolds, 1),
      "dp_friction_kpa": round(self.dp_friction_kpa, 4),
      "dp_minor_kpa": round(self.dp_minor_kpa, 4),
      "dp_static_kpa": round(self.dp_static_kpa, 4),
      "dp_total_kpa": round(self.dp_total_kpa, 4),
      "moc_wave_speed_m_s": round(self.moc_wave_speed_m_s, 2),
      "moc_reflection_period_s": round(self.moc_reflection_period_s, 4),
      "joukowsky_dp_kpa": round(self.joukowsky_dp_kpa, 2),
      "far_end_flow_ratio": round(self.far_end_flow_ratio, 4),
      "coldplate_chf_margin": round(self.coldplate_chf_margin, 4),
    }


@dataclass(frozen=True)
class ElectricalPexMetrics:
  net_id: str
  conductor_length_m: float
  bend_count: int
  cross_section_mm2: float
  phase_spacing_mm: float
  r_dc_mohm: float
  r_joint_mohm: float
  proximity_factor: float
  r_ac_total_mohm: float
  x_total_mohm: float
  z_total_mohm: float
  voltage_drop_pct: float
  eddy_loss_w_per_m: float
  hotspot_temp_c: float

  def as_dict(self) -> dict[str, Any]:
    return {
      "net_id": self.net_id,
      "discipline": "electrical",
      "conductor_length_m": round(self.conductor_length_m, 4),
      "bend_count": self.bend_count,
      "cross_section_mm2": round(self.cross_section_mm2, 1),
      "phase_spacing_mm": round(self.phase_spacing_mm, 1),
      "r_dc_mohm": round(self.r_dc_mohm, 4),
      "r_joint_mohm": round(self.r_joint_mohm, 4),
      "proximity_factor": round(self.proximity_factor, 4),
      "r_ac_total_mohm": round(self.r_ac_total_mohm, 4),
      "x_total_mohm": round(self.x_total_mohm, 4),
      "z_total_mohm": round(self.z_total_mohm, 4),
      "voltage_drop_pct": round(self.voltage_drop_pct, 4),
      "eddy_loss_w_per_m": round(self.eddy_loss_w_per_m, 2),
      "hotspot_temp_c": round(self.hotspot_temp_c, 2),
    }


def _swamee_jain_f(re: float, rel_rough: float) -> float:
  if re <= 0.0:
    return 0.02
  if re < 2300.0:
    return 64.0 / max(1.0, re)
  term = rel_rough / 3.7 + 5.74 / (re ** 0.9)
  return 0.25 / (math.log10(max(1e-12, term)) ** 2)


def _crane_ft(dn_mm: int) -> float:
  d_m = dn_mm / 1000.0
  rel = _DEFAULT_ROUGHNESS_M / d_m
  return 0.25 / (math.log10(max(1e-12, rel / 3.7)) ** 2)


def _moc_wave_speed(inner_d_m: float, wall_t_m: float = 0.0035, bulk_gpa: float = 2.25, youngs_gpa: float = 193.0) -> float:
  k_fluid = bulk_gpa * 1e9
  e_pipe = youngs_gpa * 1e9
  denom = _DEFAULT_PG25_RHO * (1.0 / k_fluid + (inner_d_m / max(1e-4, wall_t_m)) / e_pipe)
  return math.sqrt(1.0 / max(1e-12, denom))


def _analyze_polyline_geometry(
  waypoints: list[tuple[float, float, float]] | tuple[tuple[float, float, float], ...],
  *,
  net_id: str,
  connected: bool = True,
) -> tuple[float, int, int, float]:
  if (not isinstance(net_id, str) or not net_id.strip() or connected is not True
      or not isinstance(waypoints, (list, tuple)) or len(waypoints) < 2
      or any(not isinstance(p, (list, tuple)) or len(p) != 3 or not all(map(finite_scalar, p)) for p in waypoints)):
    raise OpenRouteLvsError(f"L2 route {net_id!r} is open or has fewer than 2 connected waypoints.", net_id=net_id)
  total_len = 0.0
  b90 = 0
  b45 = 0
  pts = [(float(p[0]), float(p[1]), float(p[2])) for p in waypoints]
  for i in range(len(pts) - 1):
    seg = math.dist(pts[i], pts[i + 1])
    if not math.isfinite(seg) or seg <= 1e-6:
      raise OpenRouteLvsError(f"Invalid segment {i} of {net_id!r}.", net_id=net_id)
    total_len += seg
  if total_len <= 1e-5:
    raise OpenRouteLvsError(f"L2 route {net_id!r} has zero physical length.", net_id=net_id)
  for i in range(1, len(pts) - 1):
    v1 = (pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1], pts[i][2] - pts[i - 1][2])
    v2 = (pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1], pts[i + 1][2] - pts[i][2])
    l1, l2 = math.hypot(*v1), math.hypot(*v2)
    if l1 <= 1e-6 or l2 <= 1e-6:
      continue
    cos_a = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]) / (l1 * l2)))
    ang = math.degrees(math.acos(cos_a))
    if ang >= 70.0:
      b90 += 1
    elif ang >= 25.0:
      b45 += 1
  return total_len, b90, b45, pts[-1][2] - pts[0][2]


def extract_hydraulic_pex(
  *,
  net_id: str,
  waypoints: list[tuple[float, float, float]] | tuple[tuple[float, float, float], ...],
  dn_mm: int,
  mass_flow_kg_s: float,
  ubend_count: int = 0,
  reducer_count: int = 0,
  connected: bool = True,
  pump_head_kpa: float = 210.0,
  nominal_chf_ratio: float = 1.48,
) -> HydraulicPexMetrics:
  total_len, b90, b45, elev_delta = _analyze_polyline_geometry(waypoints, net_id=net_id, connected=connected)
  if (type(dn_mm) is not int or dn_mm <= 0
      or any(type(x) is not int or x < 0 for x in (ubend_count, reducer_count))
      or any(not finite_scalar(x) or x <= 0 for x in (mass_flow_kg_s, pump_head_kpa, nominal_chf_ratio))):
    raise ValueError(f"PEX-HYDRAULIC-INPUT: {net_id}")
  inner_d_m = (dn_mm / 1000.0) * 0.94
  area_m2 = 0.25 * math.pi * inner_d_m * inner_d_m
  vol_flow_m3_s = mass_flow_kg_s / _DEFAULT_PG25_RHO
  vel = vol_flow_m3_s / area_m2
  re = (_DEFAULT_PG25_RHO * vel * inner_d_m) / _DEFAULT_PG25_MU
  f_darcy = _swamee_jain_f(re, _DEFAULT_ROUGHNESS_M / inner_d_m)
  f_t = _crane_ft(dn_mm)

  k_90 = 20.0 * f_t
  k_45 = 16.0 * f_t
  k_ubend_extra = 0.12 * 4.0 * k_90 * ubend_count
  k_minor_total = b90 * k_90 + b45 * k_45 + k_ubend_extra + 0.25 * reducer_count

  q_dyn_pa = 0.5 * _DEFAULT_PG25_RHO * vel * vel
  dp_friction_kpa = (f_darcy * (total_len / inner_d_m) * q_dyn_pa) / 1000.0
  dp_minor_kpa = (k_minor_total * q_dyn_pa) / 1000.0
  dp_static_kpa = (_DEFAULT_PG25_RHO * _GRAVITY * elev_delta) / 1000.0
  dp_total_kpa = dp_friction_kpa + dp_minor_kpa + dp_static_kpa

  wall_t = 0.0028 if dn_mm <= 100 else (0.0034 if dn_mm <= 150 else 0.0040)
  wave_speed = _moc_wave_speed(inner_d_m, wall_t_m=wall_t)
  reflection_s = (2.0 * total_len) / max(1.0, wave_speed)
  # Instantaneous full stop. Pa -> kPa only. Finite closure is a separate transient.
  joukowsky_dp_kpa = (_DEFAULT_PG25_RHO * wave_speed * vel) / 1000.0

  # Reference head ratio at imposed flow, not a solved branch discharge.
  avail_for_branch = max(0.0, pump_head_kpa - dp_total_kpa)
  flow_ratio = math.sqrt(avail_for_branch / pump_head_kpa)
  chf_margin = nominal_chf_ratio * (flow_ratio ** 0.72)

  return HydraulicPexMetrics(
    net_id=net_id,
    dn_mm=dn_mm,
    inner_diameter_m=inner_d_m,
    total_length_m=total_len,
    bend_90_count=b90,
    bend_45_count=b45,
    ubend_count=ubend_count,
    reducer_count=reducer_count,
    elevation_delta_m=elev_delta,
    k_minor_total=k_minor_total,
    darcy_f=f_darcy,
    velocity_m_s=vel,
    reynolds=re,
    dp_friction_kpa=dp_friction_kpa,
    dp_minor_kpa=dp_minor_kpa,
    dp_static_kpa=dp_static_kpa,
    dp_total_kpa=dp_total_kpa,
    moc_wave_speed_m_s=wave_speed,
    moc_reflection_period_s=reflection_s,
    joukowsky_dp_kpa=joukowsky_dp_kpa,
    far_end_flow_ratio=flow_ratio,
    coldplate_chf_margin=chf_margin,
  )


def extract_electrical_pex(
  *,
  net_id: str,
  waypoints: list[tuple[float, float, float]] | tuple[tuple[float, float, float], ...],
  rated_current_a: float,
  line_voltage_v: float = 415.0,
  cross_section_mm2: float,
  phase_spacing_mm: float,
  ambient_c: float = 35.0,
  connected: bool = True,
) -> ElectricalPexMetrics:
  total_len, b90, b45, _ = _analyze_polyline_geometry(waypoints, net_id=net_id, connected=connected)
  total_bends = b90 + b45

  if (any(not finite_scalar(x) or x <= 0 for x in (rated_current_a, line_voltage_v, cross_section_mm2, phase_spacing_mm))
      or not finite_scalar(ambient_c) or ambient_c <= -273.15 or phase_spacing_mm < 8.0):
    raise ValueError(f"PEX-ELECTRICAL-INPUT: {net_id}")
  area_m2 = cross_section_mm2 * 1e-6
  temp_factor = 1.0 + _CU_ALPHA_TEMP * ((ambient_c + 35.0) - 20.0)
  r_dc_ohm = (_CU_RHO_OHM_M * temp_factor * total_len) / area_m2
  r_joint_ohm = total_bends * 8.5e-5
  proximity_factor = 1.06 + 0.52 * ((18.0 / phase_spacing_mm) ** 2)
  r_ac_ohm = r_dc_ohm * proximity_factor + r_joint_ohm
  x_ohm = (7.2e-5 + 1.2e-6 * math.log(max(2.0, phase_spacing_mm))) * total_len
  z_ohm = math.hypot(r_ac_ohm, x_ohm)

  pf = 0.95
  sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))
  v_drop_v = math.sqrt(3.0) * rated_current_a * (r_ac_ohm * pf + x_ohm * sin_phi)
  v_drop_pct = (v_drop_v / line_voltage_v) * 100.0

  r_per_m = r_ac_ohm / max(1e-6, total_len)
  eddy_loss_w_m = 3.0 * (rated_current_a ** 2) * r_per_m * (1.0 + 0.14 * total_bends)
  hotspot_c = ambient_c + eddy_loss_w_m * 0.115 * (1.0 + 0.22 * max(0.0, (22.0 - phase_spacing_mm) / 10.0))

  return ElectricalPexMetrics(
    net_id=net_id,
    conductor_length_m=total_len,
    bend_count=total_bends,
    cross_section_mm2=cross_section_mm2,
    phase_spacing_mm=phase_spacing_mm,
    r_dc_mohm=r_dc_ohm * 1000.0,
    r_joint_mohm=r_joint_ohm * 1000.0,
    proximity_factor=proximity_factor,
    r_ac_total_mohm=r_ac_ohm * 1000.0,
    x_total_mohm=x_ohm * 1000.0,
    z_total_mohm=z_ohm * 1000.0,
    voltage_drop_pct=v_drop_pct,
    eddy_loss_w_per_m=eddy_loss_w_m,
    hotspot_temp_c=hotspot_c,
  )


def run_full_loop_pex(
  *,
  routes: list[dict[str, Any]],
  hydraulic_flow_kg_s: float | None = None,
  electrical_current_a: float | None = None,
  phase_spacing_mm: float | None = None,
  pump_head_kpa: float = 210.0,
) -> dict[str, Any]:
  hydraulic_results: list[dict[str, Any]] = []
  electrical_results: list[dict[str, Any]] = []
  diagnostics: list[dict[str, Any]] = []

  seen = set()
  def missing(target, field):
    diagnostics.append({"code": "PEX-MISSING-INPUT", "severity": "indeterminate", "target": target, "field": field,
                        "message": f"Missing declared {field} for {target}."})

  for route in routes:
    net_id = route.get("net_id")
    if not isinstance(net_id, str) or not net_id.strip() or net_id in seen:
      raise ValueError(f"PEX-NET-IDENTITY: {net_id!r}")
    seen.add(net_id)
    disc = str(route.get("discipline") or "").lower()
    pts = route.get("waypoints") or []
    if route.get("connected") is False or len(pts) < 2:
      raise OpenRouteLvsError(f"Disconnected L2 route stub detected: {net_id!r}", net_id=net_id)
    if route.get("connected") is not True:
      missing(net_id, "connected")
      continue
    if disc in ("tcs", "fws", "hydraulic", "hvac-water", "piping"):
      flow = route.get("mass_flow_kg_s", hydraulic_flow_kg_s)
      if flow is None or route.get("dn_mm") is None:
        missing(net_id, "mass_flow_kg_s" if flow is None else "dn_mm")
        continue
      metrics = extract_hydraulic_pex(
        net_id=net_id,
        waypoints=pts,
        dn_mm=route["dn_mm"],
        mass_flow_kg_s=flow,
        ubend_count=route.get("ubend_count", 0),
        reducer_count=route.get("reducer_count", 0),
        connected=True,
        pump_head_kpa=pump_head_kpa,
      )
      hydraulic_results.append({**metrics.as_dict(), "imposed_flow_kg_s": flow, "solved_flow_kg_s": None})
      if metrics.dp_total_kpa >= pump_head_kpa:
        diagnostics.append({"code": "PEX-HEAD-EXHAUSTED", "severity": "error", "target": net_id,
                            "message": f"Required {metrics.dp_total_kpa:.3f} kPa exhausts {pump_head_kpa:g} kPa."})
      if metrics.coldplate_chf_margin < 1.15:
        diagnostics.append({
          "code": "TRC-CHF-MARGIN-LOW",
          "severity": "error" if metrics.coldplate_chf_margin < 1.0 else "warning",
          "domain": "TRC",
          "target": net_id,
          "message": (
            f"PEX back-annotation: {net_id} dp={metrics.dp_total_kpa:.1f} kPa "
            f"({metrics.ubend_count} U-bends) reduces far-end flow to {metrics.far_end_flow_ratio * 100:.1f}%."
          ),
        })
    elif disc in ("electrical", "power", "busway"):
      inputs = {"rated_current_a": route.get("rated_current_a", electrical_current_a),
                "cross_section_mm2": route.get("cross_section_mm2"),
                "phase_spacing_mm": route.get("phase_spacing_mm", phase_spacing_mm)}
      absent = [key for key, value in inputs.items() if value is None]
      if absent:
        for key in absent:
          missing(net_id, key)
        continue
      metrics = extract_electrical_pex(net_id=net_id, waypoints=pts, **inputs, connected=True)
      electrical_results.append({**metrics.as_dict(), "imposed_current_a": inputs["rated_current_a"]})
      if metrics.hotspot_temp_c > 95.0:
        diagnostics.append({
          "code": "EEO-BUSBAR-EDDY-HOTSPOT",
          "severity": "error",
          "domain": "EEO",
          "target": net_id,
          "message": f"PEX back-annotation: {net_id} eddy hotspot {metrics.hotspot_temp_c:.1f} C > 95.0 C.",
        })

    elif disc not in ("drainage", "hvac"):
      missing(net_id, "supported discipline")
  if not (hydraulic_results or electrical_results):
    missing("network", "hydraulic or electrical branches")
  screen = combine_statuses(("fail" if d["severity"] == "error" else d["severity"] for d in diagnostics
                             if d["severity"] in {"error", "indeterminate"}), empty="pass")
  # Polylines do not supply nodal balances or a pump/system operating point.
  status = combine_statuses([screen, "indeterminate"])
  return {
    "schema_version": 1,
    "status": status,
    "screen_status": screen,
    "scope": "imposed-load branch estimates only",
    "hydraulic": hydraulic_results,
    "electrical": electrical_results,
    "summary": {
      "hydraulic_branches": len(hydraulic_results),
      "electrical_branches": len(electrical_results),
      "sum_branch_dp_kpa": round(sum(h["dp_total_kpa"] for h in hydraulic_results), 3) if hydraulic_results else None,
      "min_coldplate_chf_margin": min((h["coldplate_chf_margin"] for h in hydraulic_results), default=None),
      "max_busbar_hotspot_c": max((e["hotspot_temp_c"] for e in electrical_results), default=None),
      "conservation_balanced": None,
      "conservation_status": "indeterminate",
      "reason": "PEX-NODAL-BALANCES-UNSOLVED",
    },
    "diagnostics": diagnostics,
  }
