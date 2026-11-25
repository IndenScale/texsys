"""Geometry-to-Physics Parasitic Extractor (PEX) for Compute Tray Hot-Swap.

Computes exact wave speed (Korteweg equation with gas-entrainment correction),
manifold cross-sections, inertance, hydraulic resistances, U-slot tray Z-coordinates,
and cold-plate thermal capacitances directly from ``src/rack_geometry.json``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TrayGeometrySlot:
  index: int  # 1..18
  tray_id: str
  u_slot: int
  z_center_m: float
  manifold_node_idx: int  # 0 (bottom) .. N-1 (top)


@dataclass(frozen=True)
class ExtractedRackPhysics:
  raw: dict[str, Any]
  trays: tuple[TrayGeometrySlot, ...]
  manifold_nodes: int
  manifold_dz_m: float
  manifold_area_m2: float
  manifold_wave_speed_m_s: float
  branch_area_m2: float
  uqd_area_m2: float
  branch_inertance_pa_s2_m3: float
  whip_area_m2: float
  whip_inertance_pa_s2_m3: float
  whip_resistance_pa_s2_m6: float
  cold_plate_k_pa_s2_m6: float
  bmqc_open_k_pa_s2_m6: float
  coolant_rho: float
  coolant_cp: float
  fluid_thermal_cap_j_k: float
  metal_thermal_cap_j_k: float
  silicon_thermal_cap_j_k: float
  manifold_volume_l: float
  total_rack_coolant_volume_l: float

  def as_dict(self) -> dict[str, Any]:
    return {
      "schema_version": 1,
      "kind": "tray-hotswap-pex",
      "source_model": self.raw["model"],
      "manifold": {
        "nodes": self.manifold_nodes,
        "dz_m": round(self.manifold_dz_m, 5),
        "area_m2": round(self.manifold_area_m2, 7),
        "wave_speed_m_s": round(self.manifold_wave_speed_m_s, 2),
        "volume_each_l": round(self.manifold_volume_l, 3),
        "total_rack_coolant_volume_l": round(self.total_rack_coolant_volume_l, 3),
      },
      "branch": {
        "uqd_bore_area_m2": round(self.uqd_area_m2, 7),
        "hose_area_m2": round(self.branch_area_m2, 7),
        "inertance_pa_s2_m3": round(self.branch_inertance_pa_s2_m3, 1),
        "cold_plate_k_pa_s2_m6": round(self.cold_plate_k_pa_s2_m6, 1),
        "bmqc_open_k_pa_s2_m6": round(self.bmqc_open_k_pa_s2_m6, 1),
      },
      "whip_hose": {
        "area_m2": round(self.whip_area_m2, 7),
        "inertance_pa_s2_m3": round(self.whip_inertance_pa_s2_m3, 1),
        "resistance_pa_s2_m6": round(self.whip_resistance_pa_s2_m6, 1),
      },
      "thermal_capacitances_j_k": {
        "gpu_silicon": round(self.silicon_thermal_cap_j_k, 2),
        "cold_plate_metal": round(self.metal_thermal_cap_j_k, 2),
        "tray_coolant": round(self.fluid_thermal_cap_j_k, 2),
      },
      "trays": [
        {
          "index": t.index,
          "tray_id": t.tray_id,
          "u_slot": t.u_slot,
          "z_center_m": round(t.z_center_m, 4),
          "manifold_node_idx": t.manifold_node_idx,
        }
        for t in self.trays
      ],
    }


def compute_wave_speed(
  *,
  bulk_modulus_pa: float,
  rho: float,
  diameter_m: float,
  wall_thickness_m: float,
  youngs_modulus_pa: float,
  poisson_ratio: float,
  gas_fraction: float,
  reference_pressure_pa_abs: float,
) -> float:
  """Korteweg water-hammer wave speed with homogeneous entrained micro-gas correction."""
  gamma_gas = 1.4
  # Effective fluid compressibility including tiny entrained air/gas volume fraction
  inv_k_eff = (1.0 - gas_fraction) / bulk_modulus_pa + gas_fraction / (gamma_gas * reference_pressure_pa_abs)
  k_eff = 1.0 / inv_k_eff
  # Pipe wall restraint factor (anchored against axial movement: 1 - nu^2)
  psi = 1.0 - poisson_ratio * poisson_ratio
  denom = 1.0 + (k_eff * diameter_m / (youngs_modulus_pa * wall_thickness_m)) * psi
  return math.sqrt((k_eff / rho) / denom)


def extract_rack_physics(
  geometry_path: Path,
  *,
  gas_fraction_override: float | None = None,
) -> ExtractedRackPhysics:
  raw = json.loads(geometry_path.read_text(encoding="utf-8"))
  rack = raw["rack"]
  tray_spec = rack["tray"]
  cp_spec = tray_spec["cold_plate"]
  bmqc = rack["bmqc"]
  man = rack["manifold"]
  cdu = raw["cdu"]
  cool = raw["coolant"]

  rho = float(cool["density_kg_m3"])
  cp = float(cool["cp_j_kgk"])
  k_f = float(cool["bulk_modulus_gpa"]) * 1e9
  gas_frac = float(cool["nominal_gas_fraction"]) if gas_fraction_override is None else float(gas_fraction_override)
  p_ref_abs = (float(cdu["nominal_supply_pressure_kpa_g"]) + float(cool["atmospheric_pressure_kpa_abs"])) * 1e3

  d_man = float(man["inner_diameter_m"])
  e_wall = float(man["wall_thickness_m"])
  e_mod = float(man["youngs_modulus_gpa"]) * 1e9
  nu = float(man["poisson_ratio"])
  l_man = float(man["length_m"])
  n_nodes = int(man["discretization_nodes"])
  dz = l_man / (n_nodes - 1)
  a_man = math.pi * (d_man ** 2) / 4.0

  c_man = compute_wave_speed(
    bulk_modulus_pa=k_f,
    rho=rho,
    diameter_m=d_man,
    wall_thickness_m=e_wall,
    youngs_modulus_pa=e_mod,
    poisson_ratio=nu,
    gas_fraction=gas_frac,
    reference_pressure_pa_abs=p_ref_abs,
  )

  # Map 18 compute trays (9 lower + 9 upper around 9 central NVSwitch trays) to exact Z & manifold node
  u_h = float(rack["u_height_m"])
  base_z = float(rack["base_z_m"])
  z_bot = float(man["bottom_z_m"])
  trays: list[TrayGeometrySlot] = []
  for i in range(1, 19):
    if i <= 9:
      u_slot = int(rack["lower_compute_u_start"]) + (i - 1)
    else:
      u_slot = int(rack["upper_compute_u_start"]) + (i - 10)
    z_c = base_z + (u_slot - 0.5) * u_h
    node_idx = max(1, min(n_nodes - 2, int(round((z_c - z_bot) / dz))))
    trays.append(
      TrayGeometrySlot(
        index=i,
        tray_id=f"tray-{i:02d}",
        u_slot=u_slot,
        z_center_m=z_c,
        manifold_node_idx=node_idx,
      )
    )

  # Branch & UQD hydraulics: Q_nom = 8.5 L/min = 1.4167e-4 m^3/s
  q_nom_m3_s = float(tray_spec["nominal_flow_lpm"]) / 60000.0
  dp_cp_pa = float(cp_spec["nominal_dp_kpa"]) * 1e3
  k_cp = dp_cp_pa / (q_nom_m3_s ** 2)

  # Two BMQCs in series (supply + return), each with Cv [L/min / sqrt(bar)]
  cv_each = float(bmqc["full_open_cv_lpm_bar05"])
  # dP_bar = (Q_lpm / Cv)^2 -> dP_pa = 1e5 * ((Q_m3s * 60000) / Cv)^2
  k_bmqc_pair = 2.0 * 1e5 * ((60000.0 / cv_each) ** 2)

  d_uqd = float(bmqc["bore_diameter_m"])
  a_uqd = math.pi * (d_uqd ** 2) / 4.0
  d_hose = float(bmqc["branch_hose_id_m"])
  a_hose = math.pi * (d_hose ** 2) / 4.0
  l_hose = float(bmqc["branch_hose_length_m"])
  # Fluid inertance I = rho * L / A (supply + return hoses + cold plate channel)
  l_cp = float(cp_spec["channel_length_m"])
  a_cp = float(cp_spec["internal_volume_l"]) * 1e-3 / l_cp
  branch_inertance = rho * (2.0 * l_hose / a_hose + l_cp / a_cp + 0.08 / a_uqd)

  # Whip hose from CDU to rack manifold
  whip = cdu["whip_hose"]
  d_whip = float(whip["inner_diameter_m"])
  a_whip = math.pi * (d_whip ** 2) / 4.0
  l_whip = float(whip["length_m"])
  whip_inertance = rho * l_whip / a_whip
  whip_k = float(whip["minor_loss_k"]) * rho / (2.0 * a_whip * a_whip)

  # Thermal capacitances per tray
  fluid_cap = float(cp_spec["internal_volume_l"]) * 1e-3 * rho * cp
  metal_cap = float(cp_spec["metal_mass_kg"]) * float(cp_spec["metal_cp_j_kgk"])
  si_cap = float(cp_spec["gpu_silicon_thermal_cap_j_k"])

  man_vol_l = a_man * l_man * 1000.0
  tot_vol_l = 2.0 * man_vol_l + 18.0 * float(cp_spec["internal_volume_l"]) + 2.0 * a_whip * l_whip * 1000.0

  return ExtractedRackPhysics(
    raw=raw,
    trays=tuple(trays),
    manifold_nodes=n_nodes,
    manifold_dz_m=dz,
    manifold_area_m2=a_man,
    manifold_wave_speed_m_s=c_man,
    branch_area_m2=a_hose,
    uqd_area_m2=a_uqd,
    branch_inertance_pa_s2_m3=branch_inertance,
    whip_area_m2=a_whip,
    whip_inertance_pa_s2_m3=whip_inertance,
    whip_resistance_pa_s2_m6=whip_k,
    cold_plate_k_pa_s2_m6=k_cp,
    bmqc_open_k_pa_s2_m6=k_bmqc_pair,
    coolant_rho=rho,
    coolant_cp=cp,
    fluid_thermal_cap_j_k=fluid_cap,
    metal_thermal_cap_j_k=metal_cap,
    silicon_thermal_cap_j_k=si_cap,
    manifold_volume_l=man_vol_l,
    total_rack_coolant_volume_l=tot_vol_l,
  )
