"""Deterministic generator and verifier for 14 three-tier electrical ancillary & substation PDK modules."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(TOOLS_DIR))

from _pdk_tier_builder import (  # noqa: E402
  build_power_simulation_doc,
  dump_json,
  render_engineering_geometry_usda,
  render_internal_payload_usda,
  toml_quote,
)
from texsys.asset_tiers import inspect_three_tier_module  # noqa: E402
from texsys.simready_adapter import check_pdk_simready_projection, project_pdk_simready_surface  # noqa: E402

MODULES_ROOT = REPO_ROOT / "packages" / "electrical" / "src" / "library" / "modules"


def _pascal_case(slug: str) -> str:
  return "".join(part.capitalize() for part in slug.split("-") if part)


def _port(direction: str, kind: str, max_conn: int = 1) -> dict[str, Any]:
  return {"direction": direction, "kind": kind, "max_connections": max_conn}


def _symbol_svg(title: str, subtitle: str, ports: dict[str, dict[str, Any]]) -> str:
  h = max(130, 52 + len(ports) * 18)
  lines = [
    f'<svg xmlns="http://www.w3.org/2000/svg" width="240" height="{h}" viewBox="0 0 240 {h}">',
    f'  <rect x="18" y="10" width="204" height="{h - 20}" rx="6" fill="#eff6ff" stroke="#1e3a8a" stroke-width="2" />',
    f'  <text x="120" y="30" text-anchor="middle" font-size="11" font-weight="bold" fill="#0f172a">{title}</text>',
    f'  <text x="120" y="45" text-anchor="middle" font-size="9" fill="#475569">{subtitle}</text>',
  ]
  for idx, pname in enumerate(sorted(ports)):
    cy = 60 + idx * 16
    lines.append(f'  <circle id="port-{pname}" data-port="{pname}" cx="10" cy="{cy}" r="4" fill="#2563eb" />')
    lines.append(f'  <text x="26" y="{cy + 3}" font-size="9" fill="#1e293b">{pname}</text>')
  lines.append("</svg>\n")
  return "\n".join(lines)


def _module_defs() -> list[dict[str, Any]]:
  return [
    # --- Stage 2: 10 Key Ancillaries & Protective Components ---
    {
      "slug": "elec-shaped-copper-busbar",
      "name": "异形折弯铜排 (T2 镀银绝缘铜排 1600A/3200A)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "CU-TMY-3X100X10-Z",
      "source": "GB/T 5585.1 / IEC 61439-1 异形 Z/L 弯铜母排与热缩绝缘护套参考规格",
      "envelope_m": [1.2, 0.24, 0.16],
      "mass_kg": 38.4,
      "datum_ref": "DATUM-BUSBAR-LAP-A",
      "electrical": {"voltage_kv": 0.4, "rated_a": 2500.0, "icw_1s_ka": 65.0, "ip_ka": 143.0, "r_mohm_per_m": 0.0185, "x_mohm_per_m": 0.012},
      "fire": {"rating_hours": 2.0, "combustible_class": "A-Cu-UL94V0Sleeve", "standard": "UL 94 V-0 / IEC 61439"},
      "ports": {"line_in": _port("in", "ac-power"), "line_out": _port("out", "ac-power")},
      "interfaces": {
        "line_in": {"position_m": [0.0, 0.06, 0.05], "normal": [-1, 0, 0], "spec": "T2 Copper lap pad M12x4"},
        "line_out": {"position_m": [1.2, 0.18, 0.11], "normal": [1, 0, 0], "spec": "Offset Z-bent T2 Copper lap pad"},
      },
      "properties": {"category": "busbar", "material": "T2-Copper-AgPlated", "cross_section_mm2": 1000.0, "max_temp_rise_k": 65.0, "rated_a": 2500.0},
      "parts": [
        {"id": "Copper_Leg_In", "role": "conductor", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.52, 0.12, 0.06], "color": [0.85, 0.50, 0.20]},
        {"id": "Copper_Offset_Riser", "role": "conductor-bend", "shape": "box", "origin_m": [0.46, 0.0, 0.04], "size_m": [0.28, 0.24, 0.08], "color": [0.85, 0.50, 0.20]},
        {"id": "Copper_Leg_Out", "role": "conductor", "shape": "box", "origin_m": [0.68, 0.12, 0.10], "size_m": [0.52, 0.12, 0.06], "color": [0.85, 0.50, 0.20]},
      ],
      "layers": [
        {"name": "Silver-Contact-Plating", "role": "lap-plating", "thickness_mm": 0.05, "material": "Ag-Plating", "combustible_class": "A"},
        {"name": "HeatShrink-Busbar-Insulation", "role": "insulation-sleeve", "thickness_mm": 1.6, "material": "Halogen-Free-PO", "combustible_class": "V0"},
      ],
      "tolerances": [
        {
          "chain_id": "busbar-z-offset-stackup",
          "description": "CNC bending offset tolerance vs cabinet terminal slot",
          "datum_ref": "DATUM-BUSBAR-LAP-A",
          "contributors": [
            {"name": "Bend-Angle-Springback", "nominal_mm": 3.0, "plus_mm": 1.2, "minus_mm": 1.2, "category": "fabrication"},
            {"name": "Hole-Punch-Pitch", "nominal_mm": 0.0, "plus_mm": 0.5, "minus_mm": 0.5, "category": "fabrication"},
          ],
          "compensation": {"mechanism": "Slotted bolt hole + braided shunt", "plus_mm": 3.0, "minus_mm": 3.0},
          "allowable_gap_min_mm": 0.0,
          "allowable_gap_max_mm": 6.0,
        }
      ],
      "ancillaries": [
        {"name": "Ag-Lap-Contact-Plating", "role": "surface-finish", "material": "Silver", "physical_params": {"thickness_um": 12.0}},
        {"name": "Halogen-Free-Sleeve", "role": "phase-insulation", "material": "Crosslinked-PO", "physical_params": {"dielectric_kv": 12.0}},
      ],
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "shaped-cu-busbar-2500a",
        "state": "calibrated-reference",
        "source": "IEC 61439-1 / GB 7251.1 copper busbar thermal rise curve",
        "uncertainty_pct": 3.0,
        "operating_envelope": {"rated_a": 2500.0, "max_ambient_c": 50.0},
        "axes": [{"name": "load_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]}, {"name": "ambient_c", "unit": "degC", "values": [25.0, 35.0, 45.0, 50.0]}],
        "outputs": {
          "temp_rise_k": {"unit": "K", "min_bound": 0.0, "max_bound": 65.0, "values": [[4.5, 4.6, 4.7, 4.8], [16.5, 17.0, 17.4, 17.8], [36.0, 37.0, 38.0, 38.8], [60.0, 61.5, 63.0, 64.2]]},
        },
      },
    },
    {
      "slug": "elec-busbar-lap-joint",
      "name": "铜排搭接与软连接搭建副 (Belleville 碟簧锁附 + 导电膏)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "CU-LAP-4XM12-FLEX",
      "source": "IEC 61439-1 / DIN 43673 母排螺栓搭接与多片软铜带膨胀节参考规范",
      "envelope_m": [0.36, 0.16, 0.12],
      "mass_kg": 7.6,
      "datum_ref": "DATUM-LAP-INTERFACE",
      "electrical": {"voltage_kv": 0.4, "rated_a": 3200.0, "contact_resistance_uohm": 4.2, "bolt_torque_nm": 85.0},
      "fire": {"rating_hours": 2.0, "combustible_class": "A-Metallic-Joint", "standard": "IEC 61439-1"},
      "ports": {"joint_in": _port("in", "ac-power"), "joint_out": _port("out", "ac-power")},
      "interfaces": {
        "joint_in": {"position_m": [0.0, 0.08, 0.06], "normal": [-1, 0, 0], "spec": "4xM12 lap clamp interface"},
        "joint_out": {"position_m": [0.36, 0.08, 0.06], "normal": [1, 0, 0], "spec": "Flexible laminated shunt outlet"},
      },
      "properties": {"category": "busbar-joint", "bolt_grade": "10.9S", "contact_uohm": 4.2, "rated_a": 3200.0},
      "parts": [
        {"id": "Lap_Clamping_Plate_Top", "role": "clamping", "shape": "box", "origin_m": [0.04, 0.0, 0.08], "size_m": [0.16, 0.16, 0.04], "color": [0.40, 0.44, 0.48]},
        {"id": "Flexible_Copper_Laminates", "role": "flex-shunt", "shape": "box", "origin_m": [0.0, 0.02, 0.02], "size_m": [0.36, 0.12, 0.06], "color": [0.88, 0.52, 0.22]},
        {"id": "Lap_Clamping_Plate_Bot", "role": "clamping", "shape": "box", "origin_m": [0.04, 0.0, 0.0], "size_m": [0.16, 0.16, 0.02], "color": [0.40, 0.44, 0.48]},
      ],
      "layers": [
        {"name": "Silver-Copper-Contact-Grease", "role": "anti-oxidation", "thickness_mm": 0.2, "material": "Silver-Silicone-Paste", "combustible_class": "A"},
      ],
      "tolerances": [
        {
          "chain_id": "lap-joint-clamp-flatness",
          "description": "Bolt stack flatness vs Belleville spring washer compression",
          "datum_ref": "DATUM-LAP-INTERFACE",
          "contributors": [
            {"name": "Busbar-Flatness", "nominal_mm": 1.5, "plus_mm": 0.4, "minus_mm": 0.4, "category": "fabrication"},
            {"name": "Thermal-Creep", "nominal_mm": 0.0, "plus_mm": 0.3, "minus_mm": 0.3, "category": "thermal"},
          ],
          "compensation": {"mechanism": "Belleville disc spring stack", "plus_mm": 1.8, "minus_mm": 1.8},
          "allowable_gap_min_mm": 0.0,
          "allowable_gap_max_mm": 3.0,
        }
      ],
      "ancillaries": [
        {"name": "M12-10.9S-Belleville-Set", "role": "fastener", "material": "Alloy-Steel-ZnNi", "physical_params": {"torque_nm": 85.0, "count": 4}},
        {"name": "Contact-Joint-Compound", "role": "filler-paste", "material": "Zn-Ag-Grease", "physical_params": {"contact_uohm": 4.2}},
      ],
    },
    {
      "slug": "elec-mcb-air-switch",
      "name": "终端微型断路器空开 (MCB 63A-125A C/D曲线)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "MCB-4P-100A-D15",
      "source": "IEC 60898-1 / IEC 60947-2 微型空气断路器脱扣与限流曲线参考规格",
      "envelope_m": [0.072, 0.076, 0.095],
      "mass_kg": 0.68,
      "datum_ref": "DATUM-DIN-RAIL-35MM",
      "electrical": {"voltage_kv": 0.4, "in_a": 100.0, "icu_ka": 15.0, "trip_curve": "D"},
      "fire": {"rating_hours": 1.0, "combustible_class": "V0-Thermoset", "standard": "IEC 60947-2 / UL 489"},
      "ports": {"line_in": _port("in", "ac-power"), "load_out": _port("out", "ac-power")},
      "interfaces": {
        "line_in": {"position_m": [0.036, 0.038, 0.095], "normal": [0, 0, 1], "spec": "4P Box clamp top inlet 100A"},
        "load_out": {"position_m": [0.036, 0.038, 0.0], "normal": [0, 0, -1], "spec": "4P Box clamp bottom outlet 100A"},
      },
      "properties": {"category": "breaker-mcb", "rated_a": 100.0, "icu_ka": 15.0, "curve": "D"},
      "parts": [
        {"id": "Molded_Housing", "role": "insulation-body", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.072, 0.076, 0.095], "color": [0.88, 0.90, 0.94]},
      ],
      "layers": [
        {"name": "PA66-GF-FlameRetardant-Case", "role": "arc-housing", "thickness_mm": 2.5, "material": "PA66-V0", "combustible_class": "V0"},
      ],
      "tolerances": [
        {
          "chain_id": "din-rail-pitch",
          "description": "18mm pole pitch stackup vs DIN rail comb busbar",
          "datum_ref": "DATUM-DIN-RAIL-35MM",
          "contributors": [{"name": "Housing-Molding", "nominal_mm": 0.0, "plus_mm": 0.3, "minus_mm": 0.3, "category": "fabrication"}],
          "compensation": {"mechanism": "Spring DIN clip float", "plus_mm": 1.0, "minus_mm": 1.0},
        }
      ],
      "ancillaries": [
        {"name": "Internal-Deion-Arc-Plates", "role": "arc-splitting", "material": "Copper-Plated-Steel", "physical_params": {"plates": 11}},
      ],
      "tcc": {
        "schema_version": 1,
        "kind": "protection-curve",
        "device_type": "MCB-D100",
        "voltage_kv": 0.4,
        "interrupt_ka": 15.0,
        "curve": [[0.13, 22.0, 38.0], [0.5, 2.2, 4.5], [1.2, 0.015, 0.035], [15.0, 0.008, 0.02]],
      },
    },
    {
      "slug": "elec-breaker-acb-mccb",
      "name": "主馈线断路器组 (4000A 抽屉式 ACB + 630A MCCB)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "ACB-4000A-100KA-LSIG",
      "source": "IEC 60947-2 抽屉式万能断路器与电子脱扣器 L-S-I-G 配合特性参考规格",
      "envelope_m": [0.46, 0.42, 0.44],
      "mass_kg": 74.0,
      "datum_ref": "DATUM-ACB-CRADLE-BASE",
      "electrical": {"voltage_kv": 0.4, "in_a": 4000.0, "icu_ka": 100.0, "icw_1s_ka": 85.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-ArcContained", "standard": "IEC 60947-2 / IEC 61641"},
      "ports": {"line_in": _port("in", "ac-power"), "load_out": _port("out", "ac-power")},
      "interfaces": {
        "line_in": {"position_m": [0.23, 0.42, 0.34], "normal": [0, 1, 0], "spec": "Rear horizontal silver-Cu main stabs"},
        "load_out": {"position_m": [0.23, 0.42, 0.10], "normal": [0, 1, 0], "spec": "Rear horizontal outlet stabs"},
      },
      "properties": {"category": "breaker-acb", "rated_a": 4000.0, "icu_ka": 100.0, "icw_1s_ka": 85.0},
      "parts": [
        {"id": "Drawout_Cradle_Frame", "role": "mechanical-cradle", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.46, 0.38, 0.44], "color": [0.22, 0.25, 0.30]},
        {"id": "Rear_Cu_Stab_Clusters", "role": "termination", "shape": "box", "origin_m": [0.04, 0.38, 0.06], "size_m": [0.38, 0.04, 0.32], "color": [0.85, 0.50, 0.20]},
      ],
      "layers": [
        {"name": "SMC-Arc-Chamber-Wall", "role": "arc-containment", "thickness_mm": 6.0, "material": "SMC-GlassPolyester", "combustible_class": "V0"},
      ],
      "tolerances": [
        {
          "chain_id": "acb-cradle-stab-engagement",
          "description": "Cradle racking travel vs rear busbar cluster alignment",
          "datum_ref": "DATUM-ACB-CRADLE-BASE",
          "contributors": [{"name": "SheetMetal-Cassette", "nominal_mm": 0.0, "plus_mm": 1.5, "minus_mm": 1.5, "category": "fabrication"}],
          "compensation": {"mechanism": "Self-aligning tulip cluster jaws", "plus_mm": 3.5, "minus_mm": 3.5},
        }
      ],
      "ancillaries": [
        {"name": "Micrologic-LSIG-Trip-Unit", "role": "protection-relay", "material": "PCBA-Conformal", "physical_params": {"zone_selective_interlock": True}},
        {"name": "Top-Arc-Exhaust-Chimney", "role": "arc-vent", "material": "Ceramic-Steel", "physical_params": {"zero_clearance_mm": 50.0}},
      ],
      "tcc": {
        "schema_version": 1,
        "kind": "protection-curve",
        "device_type": "ACB-4000A-LSIG",
        "voltage_kv": 0.4,
        "interrupt_ka": 100.0,
        "curve": [[4.2, 12.0, 22.0], [16.0, 0.22, 0.35], [32.0, 0.06, 0.11], [100.0, 0.025, 0.055]],
      },
    },
    {
      "slug": "elec-arc-chute-quencher",
      "name": "主动灭弧器与灭弧室 (UFES <4ms 超快光弧抑制)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "UFES-ARC-QUENCH-4MS",
      "source": "IEEE C37.20.7 / IEC 61641 开关柜主动光学灭弧与磁吹灭弧栅参考规范",
      "envelope_m": [0.32, 0.26, 0.22],
      "mass_kg": 19.5,
      "datum_ref": "DATUM-SWITCHBOARD-BUS-TAP",
      "electrical": {"voltage_kv": 0.69, "max_fault_ka": 100.0, "clear_time_s": 0.0035, "arc_energy_reduction_ratio": 0.06},
      "fire": {"rating_hours": 2.0, "combustible_class": "A-PlasmaCeramic", "standard": "IEC 61641 / IEEE C37.20.7"},
      "ports": {"bus_tap": _port("inout", "ac-power"), "arc_sensor": _port("in", "signal")},
      "interfaces": {
        "bus_tap": {"position_m": [0.16, 0.26, 0.11], "normal": [0, 1, 0], "spec": "3-phase bolted shunt crowbar bus"},
        "arc_sensor": {"position_m": [0.05, 0.0, 0.11], "normal": [0, -1, 0], "spec": "Fiber-optic arc flash detector + CT"},
      },
      "properties": {"category": "arc-quencher", "clear_time_s": 0.0035, "icu_ka": 100.0},
      "parts": [
        {"id": "Vacuum_Crowbar_Chambers", "role": "quencher-core", "shape": "box", "origin_m": [0.0, 0.04, 0.0], "size_m": [0.32, 0.18, 0.22], "color": [0.76, 0.18, 0.18]},
        {"id": "Bus_Mount_Copper_Pads", "role": "termination", "shape": "box", "origin_m": [0.02, 0.22, 0.02], "size_m": [0.28, 0.04, 0.18], "color": [0.85, 0.50, 0.20]},
      ],
      "layers": [
        {"name": "Alumina-Ceramic-Arc-Shield", "role": "plasma-containment", "thickness_mm": 8.0, "material": "95%-Al2O3", "combustible_class": "A"},
      ],
      "tolerances": [
        {
          "chain_id": "ufes-bus-mount",
          "description": "Crowbar lug spacing vs main horizontal busbar pitch",
          "datum_ref": "DATUM-SWITCHBOARD-BUS-TAP",
          "contributors": [{"name": "Ceramic-Housing", "nominal_mm": 0.0, "plus_mm": 0.8, "minus_mm": 0.8, "category": "fabrication"}],
          "compensation": {"mechanism": "Slotted Cu adapter straps", "plus_mm": 2.5, "minus_mm": 2.5},
        }
      ],
      "ancillaries": [
        {"name": "Point-Fiber-Optic-Sensors", "role": "detection", "material": "PMMA-Quartz-Fiber", "physical_params": {"lux_threshold": 8000.0}},
        {"name": "Micro-Gas-Actuator-Cartridges", "role": "actuation", "material": "Sealed-Hermetic", "physical_params": {"trigger_ms": 1.2}},
      ],
      "tcc": {
        "schema_version": 1,
        "kind": "protection-curve",
        "device_type": "UFES-Quencher",
        "voltage_kv": 0.69,
        "interrupt_ka": 100.0,
        "curve": [[8.0, 0.0025, 0.0038], [100.0, 0.0022, 0.0035]],
      },
    },
    {
      "slug": "elec-power-cable-xlpe",
      "name": "中低压电力线缆 (10kV YJV22 / 1kV WDZA-YJY XLPE 铜芯)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "YJV-240MM2-XLPE-FR",
      "source": "GB/T 12706 / IEC 60502 / GB 50217 交联聚乙烯耐火电缆载流量、阻抗与最小弯曲半径",
      "envelope_m": [1.0, 0.048, 0.048],
      "mass_kg": 8.4,
      "datum_ref": "DATUM-CABLE-CENTERLINE",
      "electrical": {"voltage_kv": 0.6, "section_mm2": 240.0, "base_ampacity_a": 525.0, "r_ohm_per_km": 0.095, "x_ohm_per_km": 0.080, "k_thermal": 143.0, "min_bend_radius_factor": 12.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-IEC60331-WDZA", "standard": "IEC 60331-21 / GB/T 19666"},
      "ports": {"end_a": _port("in", "ac-power"), "end_b": _port("out", "ac-power")},
      "interfaces": {
        "end_a": {"position_m": [0.0, 0.024, 0.024], "normal": [-1, 0, 0], "spec": "240mm2 DT copper compression lug"},
        "end_b": {"position_m": [1.0, 0.024, 0.024], "normal": [1, 0, 0], "spec": "240mm2 DT copper compression lug"},
      },
      "properties": {"category": "power-cable", "mass_reference_length_m": 1.0, "section_mm2": 240.0, "outer_diameter_mm": 48.0, "base_ampacity_a": 525.0, "min_bend_radius_factor": 12.0},
      "parts": [
        {"id": "Copper_Core_XLPE_Segment", "role": "cable-core", "shape": "cylinder", "base_center_m": [0.0, 0.024, 0.024], "radius_m": 0.024, "height_m": 1.0, "axis": "X", "color": [0.16, 0.18, 0.22]},
      ],
      "layers": [
        {"name": "Mica-Fire-Tape-Wrap", "role": "fire-barrier", "thickness_mm": 0.6, "material": "Synthetic-Mica-Tape", "combustible_class": "A"},
        {"name": "XLPE-90C-Insulation", "role": "primary-insulation", "thickness_mm": 1.8, "material": "Crosslinked-PE", "combustible_class": "B1"},
        {"name": "LSZH-FlameRetardant-Sheath", "role": "outer-jacket", "thickness_mm": 2.4, "material": "WDZA-Polyolefin", "combustible_class": "B1"},
      ],
      "tolerances": [
        {
          "chain_id": "cable-lug-length-allowance",
          "description": "Cut-length slack vs compression lug termination",
          "datum_ref": "DATUM-CABLE-CENTERLINE",
          "contributors": [{"name": "Pull-Routing-Slack", "nominal_mm": 0.0, "plus_mm": 15.0, "minus_mm": 5.0, "category": "erection"}],
          "compensation": {"mechanism": "Service loop bend slack", "plus_mm": 30.0, "minus_mm": 15.0},
        }
      ],
      "ancillaries": [
        {"name": "DT-Cu-Compression-Lug-M12", "role": "termination", "material": "T2-Copper-Tinned", "physical_params": {"barrel_mm2": 240.0}},
        {"name": "Nylon-Cable-Cleats-SS", "role": "short-circuit-restraint", "material": "PA66-316SS", "physical_params": {"spacing_m": 0.6, "force_kn": 24.0}},
      ],
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "xlpe-240mm2-derating",
        "state": "calibrated-reference",
        "source": "IEC 60364-5-52 / GB 50217 XLPE 90C ambient temperature & tray grouping derating",
        "uncertainty_pct": 2.5,
        "operating_envelope": {"base_ampacity_a": 525.0, "max_conductor_c": 90.0},
        "axes": [{"name": "ambient_c", "unit": "degC", "values": [25.0, 30.0, 40.0, 50.0]}, {"name": "grouped_circuits", "unit": "count", "values": [1.0, 2.0, 4.0, 6.0]}],
        "outputs": {
          "derated_ampacity_a": {"unit": "A", "min_bound": 100.0, "values": [[546.0, 475.0, 404.0, 378.0], [525.0, 456.8, 388.5, 363.5], [477.8, 415.7, 353.5, 330.8], [430.5, 374.5, 318.6, 298.1]]},
        },
      },
    },
    {
      "slug": "elec-quick-connector-tap",
      "name": "强电快插与插接箱接头 (母线插接箱 + IEC 60309/800V 盲插头)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "TAP-63A-400A-QUICKCONN",
      "source": "IEC 60309-2 / OCP Busway Tap-Off 机械防呆快插接头规格",
      "envelope_m": [0.28, 0.22, 0.18],
      "mass_kg": 8.2,
      "datum_ref": "DATUM-TAP-RAIL-SLOT",
      "electrical": {"voltage_kv": 0.4, "rated_a": 250.0, "contact_resistance_uohm": 25.0, "ip_rating": "IP54"},
      "fire": {"rating_hours": 1.0, "combustible_class": "V0-Polycarbonate-Steel", "standard": "IEC 60309 / UL 857"},
      "ports": {"bus_tap": _port("in", "ac-power"), "whip_out": _port("out", "ac-power")},
      "interfaces": {
        "bus_tap": {"position_m": [0.14, 0.11, 0.18], "normal": [0, 0, 1], "spec": "Keyed silver-Cu busway stab"},
        "whip_out": {"position_m": [0.14, 0.0, 0.09], "normal": [0, -1, 0], "spec": "IEC 60309 5-pin quick coupler"},
      },
      "properties": {"category": "quick-connector", "rated_a": 250.0, "keyed": True, "ip_rating": "IP54"},
      "parts": [
        {"id": "Tap_Box_Chassis", "role": "enclosure", "shape": "box", "origin_m": [0.0, 0.04, 0.0], "size_m": [0.28, 0.18, 0.18], "color": [0.24, 0.36, 0.56]},
        {"id": "Quick_Plug_Socket", "role": "quick-coupler", "shape": "cylinder", "base_center_m": [0.14, 0.0, 0.09], "radius_m": 0.04, "height_m": 0.04, "axis": "Y", "color": [0.88, 0.20, 0.20]},
      ],
      "layers": [
        {"name": "EPDM-DustWater-Gasket", "role": "ip54-seal", "thickness_mm": 3.0, "material": "EPDM-Peroxide", "combustible_class": "B1"},
      ],
      "tolerances": [
        {
          "chain_id": "quick-connector-keying-float",
          "description": "Busway window cutout vs blind-mate pin radial float",
          "datum_ref": "DATUM-TAP-RAIL-SLOT",
          "contributors": [{"name": "Cutout-Position", "nominal_mm": 0.0, "plus_mm": 1.0, "minus_mm": 1.0, "category": "fabrication"}],
          "compensation": {"mechanism": "Spring-loaded BeCu guide pin", "plus_mm": 2.5, "minus_mm": 2.5},
        }
      ],
      "ancillaries": [
        {"name": "BeCu-Crown-Spring-Contacts", "role": "contact", "material": "Silvered-BeCu", "physical_params": {"mating_force_n": 65.0}},
      ],
    },
    {
      "slug": "elec-insulation-firestop",
      "name": "电气绝缘隔板与穿墙防火封堵 (GPO-3 相间绝缘 + EI 3h 阻火模块)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "INSUL-GPO3-FIRESTOP-EI3",
      "source": "UL 94 V-0 GPO-3 相间绝缘板与 GB 23864 / EN 1366-3 电气穿墙防火封堵",
      "envelope_m": [0.60, 0.24, 0.30],
      "mass_kg": 14.2,
      "datum_ref": "DATUM-PENETRATION-SLEEVE",
      "electrical": {"voltage_kv": 12.0, "cti_v": 600.0, "creepage_mm": 220.0, "dielectric_kv_mm": 16.0},
      "fire": {"rating_hours": 3.0, "combustible_class": "A-Intumescent-EI180", "standard": "GB 23864 / EN 1366-3"},
      "ports": {"wall_a": _port("inout", "structural"), "wall_b": _port("inout", "structural")},
      "interfaces": {
        "wall_a": {"position_m": [0.30, 0.0, 0.15], "normal": [0, -1, 0], "spec": "Wall sleeve front face"},
        "wall_b": {"position_m": [0.30, 0.24, 0.15], "normal": [0, 1, 0], "spec": "Wall sleeve rear face"},
      },
      "properties": {"category": "insulation-firestop", "cti_v": 600.0, "creepage_mm": 220.0, "fire_rating_hours": 3.0},
      "parts": [
        {"id": "Steel_Firestop_Frame", "role": "frame", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.60, 0.24, 0.04], "color": [0.35, 0.38, 0.42]},
        {"id": "Intumescent_Seal_Core", "role": "firestop-filler", "shape": "box", "origin_m": [0.02, 0.0, 0.04], "size_m": [0.56, 0.24, 0.22], "color": [0.80, 0.28, 0.18]},
        {"id": "GPO3_Insulation_Baffle", "role": "phase-insulator", "shape": "box", "origin_m": [0.02, 0.02, 0.26], "size_m": [0.56, 0.20, 0.04], "color": [0.85, 0.30, 0.25]},
      ],
      "layers": [
        {"name": "Intumescent-Graphite-Putty", "role": "smoke-seal", "thickness_mm": 25.0, "material": "Intumescent-Elastomer", "combustible_class": "A"},
        {"name": "GPO3-SMC-Insulator", "role": "dielectric-barrier", "thickness_mm": 8.0, "material": "GPO-3-UPGM203", "combustible_class": "V0"},
      ],
      "tolerances": [
        {
          "chain_id": "firestop-cable-annulus",
          "description": "Wall opening tolerance vs compressible EPDM/intumescent blocks",
          "datum_ref": "DATUM-PENETRATION-SLEEVE",
          "contributors": [{"name": "Masonry-Cutout", "nominal_mm": 0.0, "plus_mm": 6.0, "minus_mm": 6.0, "category": "civil"}],
          "compensation": {"mechanism": "Compressible intumescent wedges", "plus_mm": 12.0, "minus_mm": 12.0},
        }
      ],
      "ancillaries": [
        {"name": "Ceramic-Fiber-Backing-Blanket", "role": "thermal-dam", "material": "Alumina-Silicate", "physical_params": {"density_kg_m3": 128.0}},
      ],
    },
    {
      "slug": "elec-transformer-pebble-bed",
      "name": "油浸变压器灭火卵石层 (50-80mm 洗净鹅卵石 >=250mm)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "TX-PEBBLE-BED-50-80MM",
      "source": "GB 50053 §6.2.5 / IEC 61936-1 油浸变压器贮油池上部防火灭火卵石层规格",
      "envelope_m": [3.6, 2.8, 0.30],
      "mass_kg": 4450.0,
      "datum_ref": "DATUM-OIL-PIT-TOP-GRATING",
      "electrical": {"category": "pebble-bed"},
      "fire": {"rating_hours": 3.0, "combustible_class": "A-Inorganic-Quench", "standard": "GB 50053 / NFPA 850"},
      "ports": {"grating_base": _port("in", "structural"), "drain_through": _port("out", "structural")},
      "interfaces": {
        "grating_base": {"position_m": [1.8, 1.4, 0.0], "normal": [0, 0, -1], "spec": "Support interface on HDG steel grating"},
        "drain_through": {"position_m": [1.8, 1.4, 0.30], "normal": [0, 0, 1], "spec": "Transformer oil flame-quenching top"},
      },
      "properties": {"category": "pebble-bed", "bed_thickness_mm": 260.0, "pebble_diameter_min_mm": 50.0, "pebble_diameter_max_mm": 80.0, "void_porosity": 0.42},
      "parts": [
        {"id": "HDG_Steel_Bar_Grating", "role": "support-grid", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [3.6, 2.8, 0.04], "color": [0.45, 0.48, 0.52]},
        {"id": "Washed_River_Pebble_Bed", "role": "flame-quench-layer", "shape": "box", "origin_m": [0.0, 0.0, 0.04], "size_m": [3.6, 2.8, 0.26], "color": [0.58, 0.54, 0.48]},
      ],
      "layers": [
        {"name": "HDG-Steel-Grating", "role": "support", "thickness_mm": 40.0, "material": "Q235B-HDG-Bar40x5", "combustible_class": "A"},
        {"name": "Washed-River-Pebble-50-80mm", "role": "oil-flame-quench", "thickness_mm": 260.0, "material": "Siliceous-Cobble", "combustible_class": "A"},
      ],
      "tolerances": [
        {
          "chain_id": "pebble-bed-thickness",
          "description": "Grating flatness + stone grading spread vs >=250mm code floor",
          "datum_ref": "DATUM-OIL-PIT-TOP-GRATING",
          "contributors": [{"name": "Manual-Screed", "nominal_mm": 0.0, "plus_mm": 15.0, "minus_mm": 10.0, "category": "civil"}],
          "compensation": {"mechanism": "Over-fill screeding +10mm", "plus_mm": 20.0, "minus_mm": 10.0},
        }
      ],
      "ancillaries": [
        {"name": "Stainless-Mesh-Screen-15mm", "role": "anti-drop", "material": "304SS-Mesh", "physical_params": {"aperture_mm": 15.0}},
      ],
    },
    {
      "slug": "elec-oil-containment-trench",
      "name": "防渗漏事故隔油槽与集油坑 (120% 容积 + 油水分离)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "TX-OIL-PIT-TRENCH-2M3",
      "source": "GB 50053 / GB 50229 / IEEE 980 变压器防爆防火事故集油坑与总事故油池",
      "envelope_m": [3.6, 2.8, 0.55],
      "mass_kg": 4200.0,
      "datum_ref": "DATUM-SUB-YARD-PAD",
      "electrical": {"containment_volume_m3": 2.1, "oil_drain_pipe_dn_mm": 150},
      "fire": {"rating_hours": 3.0, "combustible_class": "A-C40-Impermeable", "standard": "GB 50053 / IEEE 980"},
      "ports": {"pebble_seat": _port("in", "structural"), "oil_drain": _port("out", "fws")},
      "interfaces": {
        "pebble_seat": {"position_m": [1.8, 1.4, 0.55], "normal": [0, 0, 1], "spec": "Steel grating ledge"},
        "oil_drain": {"position_m": [3.6, 1.4, 0.15], "normal": [1, 0, 0], "spec": "DN150 fire-trapped drain to main oil tank"},
      },
      "properties": {"category": "oil-containment", "effective_volume_m3": 2.1, "impermeability": "P8-EpoxyLined"},
      "parts": [
        {"id": "Impermeable_RC_Bottom_Slab", "role": "containment-floor", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [3.6, 2.8, 0.15], "color": [0.55, 0.56, 0.58]},
        {"id": "Containment_Curb_Walls", "role": "containment-wall", "shape": "box", "origin_m": [0.0, 0.0, 0.15], "size_m": [3.6, 2.8, 0.40], "color": [0.52, 0.54, 0.56]},
      ],
      "layers": [
        {"name": "Oil-Resistant-Epoxy-Lining", "role": "chemical-seal", "thickness_mm": 2.5, "material": "Phenolic-Epoxy", "combustible_class": "A"},
        {"name": "C40-P8-Waterproof-Concrete", "role": "structural-pit", "thickness_mm": 150.0, "material": "Concrete-C40-P8", "combustible_class": "A"},
      ],
      "tolerances": [
        {
          "chain_id": "oil-pit-volume-tolerance",
          "description": "Formwork & epoxy lining thickness tolerance",
          "datum_ref": "DATUM-SUB-YARD-PAD",
          "contributors": [{"name": "RC-Formwork", "nominal_mm": 0.0, "plus_mm": 8.0, "minus_mm": 5.0, "category": "civil"}],
          "compensation": {"mechanism": "Freeboard height +50mm", "plus_mm": 50.0, "minus_mm": 20.0},
        }
      ],
      "ancillaries": [
        {"name": "Water-Trap-Flame-Arrestor-Tee", "role": "flame-trap", "material": "Cast-Iron-DN150", "physical_params": {"seal_head_mm": 120.0}},
      ],
    },
    # --- Stage 3: 4 Core HV/MV Substation & Backbone Distribution Assets ---
    {
      "slug": "elec-mv-switchgear-10kv",
      "name": "10kV 铠装移开式金属开关柜 (KYN28-12 1250A/31.5kA)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "KYN28-12-1250-31.5KA",
      "source": "GB/T 3906 / IEC 62271-200 KYN28A-12 10kV 中置式开关柜与真空断路器参考规范",
      "envelope_m": [0.80, 1.50, 2.30],
      "mass_kg": 860.0,
      "datum_ref": "DATUM-MV-ROOM-CHANNEL",
      "electrical": {"voltage_kv": 10.0, "in_a": 1250.0, "icu_ka": 31.5, "icw_4s_ka": 31.5, "ip_ka": 80.0},
      "fire": {"rating_hours": 2.0, "combustible_class": "A-IAC-AFLR", "standard": "IEC 62271-200 IAC AFLR"},
      "ports": {"mv_in": _port("in", "ac-power"), "mv_out": _port("out", "ac-power")},
      "interfaces": {
        "mv_in": {"position_m": [0.40, 0.75, 2.30], "normal": [0, 0, 1], "spec": "10kV overhead main busbar chamber"},
        "mv_out": {"position_m": [0.40, 1.25, 0.0], "normal": [0, 0, -1], "spec": "Bottom 10kV XLPE feeder termination"},
      },
      "properties": {"category": "mv-switchgear", "voltage_kv": 10.0, "rated_a": 1250.0, "icu_ka": 31.5, "iac_class": "AFLR-31.5kA-1s"},
      "parts": [
        {"id": "Switchgear_Main_Cubicle", "role": "iac-enclosure", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.80, 1.50, 2.05], "color": [0.68, 0.71, 0.75]},
        {"id": "Top_Arc_Vent_Plenum", "role": "arc-relief", "shape": "box", "origin_m": [0.05, 0.15, 2.05], "size_m": [0.70, 1.20, 0.25], "color": [0.45, 0.48, 0.54]},
      ],
      "layers": [
        {"name": "Aluzinc-Sheet-IAC-Wall", "role": "arc-containment", "thickness_mm": 2.5, "material": "AZ150-Steel", "combustible_class": "A"},
      ],
      "tolerances": [
        {
          "chain_id": "mv-lineup-channel-fit",
          "description": "Adjacent cubicle lineup pitch vs base C-channel sill",
          "datum_ref": "DATUM-MV-ROOM-CHANNEL",
          "contributors": [{"name": "Panel-Width", "nominal_mm": 0.0, "plus_mm": 1.0, "minus_mm": 1.0, "category": "fabrication"}],
          "compensation": {"mechanism": "Shimmed M12 anchor slots", "plus_mm": 3.0, "minus_mm": 3.0},
        }
      ],
      "ancillaries": [
        {"name": "VCB-Vacuum-Interrupter-Truck", "role": "switching", "material": "Ceramic-CuCr", "physical_params": {"icu_ka": 31.5}},
        {"name": "MV-ColdShrink-Termination-Boot", "role": "termination", "material": "Silicone-Rubber", "physical_params": {"bil_kv": 75.0}},
      ],
      "tcc": {
        "schema_version": 1,
        "kind": "protection-curve",
        "device_type": "MV-VCB-Relay-50-51",
        "voltage_kv": 10.0,
        "interrupt_ka": 31.5,
        "curve": [[0.2, 8.0, 15.0], [1.0, 0.65, 0.95], [2.5, 0.25, 0.40], [31.5, 0.06, 0.10]],
      },
    },
    {
      "slug": "elec-oil-transformer-2500kva",
      "name": "10/0.4kV 油浸式电力变压器 (2500kVA S13-M-RL)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "S13-M-2500KVA-10-0.4",
      "source": "GB/T 1094 / IEC 60076-1 2500kVA 全密封油浸式变压器与灭火/贮油边界参考规范",
      "envelope_m": [2.40, 1.65, 2.25],
      "mass_kg": 5850.0,
      "datum_ref": "DATUM-TX-RAIL-TOP",
      "electrical": {"mv_kv": 10.0, "lv_kv": 0.4, "sn_kva": 2500.0, "uk_pct": 6.0, "p0_kw": 2.4, "pk_kw": 22.0, "oil_volume_m3": 1.45, "vector_group": "Dyn11"},
      "fire": {"rating_hours": 3.0, "combustible_class": "Mineral-Oil-Requires-Pit", "standard": "IEC 60076 / GB 50053"},
      "ports": {"mv_in": _port("in", "ac-power"), "lv_out": _port("out", "ac-power")},
      "interfaces": {
        "mv_in": {"position_m": [0.45, 0.825, 2.25], "normal": [0, 0, 1], "spec": "10kV porcelain MV bushings (ABC)"},
        "lv_out": {"position_m": [1.95, 0.825, 2.25], "normal": [0, 0, 1], "spec": "0.4kV 3600A copper flag terminals"},
      },
      "properties": {"category": "oil-transformer", "sn_kva": 2500.0, "oil_volume_m3": 1.45, "uk_pct": 6.0, "p0_kw": 2.4, "pk_kw": 22.0},
      "parts": [
        {"id": "Hermetic_Radiator_Tank", "role": "main-tank", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [2.40, 1.65, 1.85], "color": [0.24, 0.34, 0.46]},
        {"id": "MV_LV_Bushing_Turrets", "role": "bushings", "shape": "box", "origin_m": [0.25, 0.40, 1.85], "size_m": [1.90, 0.85, 0.40], "color": [0.65, 0.42, 0.24]},
      ],
      "layers": [
        {"name": "C5M-Marine-Alkyd-Tank-Coat", "role": "corrosion-shield", "thickness_mm": 0.24, "material": "Polyurethane-Zinc", "combustible_class": "A"},
      ],
      "tolerances": [
        {
          "chain_id": "oil-tx-lv-bus-alignment",
          "description": "Tank rail positioning vs LV wall-entry copper busduct",
          "datum_ref": "DATUM-TX-RAIL-TOP",
          "contributors": [{"name": "Tank-Weldment", "nominal_mm": 0.0, "plus_mm": 4.0, "minus_mm": 4.0, "category": "fabrication"}],
          "compensation": {"mechanism": "Braided copper flex links", "plus_mm": 12.0, "minus_mm": 12.0},
        }
      ],
      "ancillaries": [
        {"name": "Buchholz-Gas-Pressure-Relay", "role": "oil-protection", "material": "DieCast-Al", "physical_params": {"trip_oil_surge_m_s": 1.0}},
        {"name": "Pressure-Relief-Diaphragm", "role": "explosion-relief", "material": "Brass-Viton", "physical_params": {"open_kpa": 55.0}},
      ],
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "oil-tx-2500kva-s13",
        "state": "calibrated-reference",
        "source": "IEC 60076-1 / GB 20052 2500 kVA oil-immersed transformer loss & hotspot envelope",
        "uncertainty_pct": 2.5,
        "operating_envelope": {"sn_kva": 2500.0, "max_top_oil_c": 95.0},
        "axes": [{"name": "load_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]}, {"name": "ambient_c", "unit": "degC", "values": [20.0, 30.0, 40.0]}],
        "outputs": {
          "total_loss_kw": {"unit": "kW", "min_bound": 0.0, "values": [[3.775, 3.85, 3.92], [7.9, 8.05, 8.2], [14.775, 15.05, 15.35], [24.4, 24.85, 25.35]]},
          "efficiency": {"unit": "1", "min_bound": 0.9, "max_bound": 1.0, "values": [[0.9936, 0.9935, 0.9934], [0.9934, 0.9933, 0.9931], [0.9918, 0.9916, 0.9914], [0.9899, 0.9897, 0.9895]]},
        },
      },
    },
    {
      "slug": "elec-lv-switchboard-msb",
      "name": "0.4kV 低压主配电柜 (MNS 4000A 主进线 + 馈线)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "MNS-400V-4000A-85KA",
      "source": "IEC 61439-2 / GB 7251.1 低压抽出式主配电柜 Form 4b 参考规范",
      "envelope_m": [1.00, 1.20, 2.20],
      "mass_kg": 720.0,
      "datum_ref": "DATUM-LV-ROOM-BASE",
      "electrical": {"voltage_kv": 0.4, "in_a": 4000.0, "icw_1s_ka": 85.0, "ip_ka": 187.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-Form4b-Steel", "standard": "IEC 61439-2 Form 4b"},
      "ports": {"lv_in": _port("in", "ac-power"), "feeder_out": _port("out", "ac-power", max_conn=4)},
      "interfaces": {
        "lv_in": {"position_m": [0.50, 0.60, 2.20], "normal": [0, 0, 1], "spec": "4000A top busduct throat"},
        "feeder_out": {"position_m": [0.50, 1.20, 2.00], "normal": [0, 1, 0], "spec": "Rear cable/busway feeder exits"},
      },
      "properties": {"category": "lv-switchboard", "voltage_kv": 0.4, "rated_a": 4000.0, "icw_1s_ka": 85.0},
      "parts": [
        {"id": "ACB_Drawout_Cubicle", "role": "main-switchboard", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [1.00, 1.00, 2.20], "color": [0.52, 0.56, 0.62]},
        {"id": "Rear_Cable_Alley", "role": "termination-alley", "shape": "box", "origin_m": [0.0, 1.00, 0.0], "size_m": [1.00, 0.20, 2.20], "color": [0.38, 0.42, 0.48]},
      ],
      "layers": [
        {"name": "Form4b-Galvanized-Barriers", "role": "compartmentation", "thickness_mm": 2.0, "material": "Galvanized-Steel", "combustible_class": "A"},
      ],
      "tolerances": [
        {
          "chain_id": "msb-busduct-throat",
          "description": "Cabinet top busway throat vs overhead busduct feeder flange",
          "datum_ref": "DATUM-LV-ROOM-BASE",
          "contributors": [{"name": "Lineup-Tolerance", "nominal_mm": 0.0, "plus_mm": 3.0, "minus_mm": 3.0, "category": "erection"}],
          "compensation": {"mechanism": "Flexible copper throat links", "plus_mm": 8.0, "minus_mm": 8.0},
        }
      ],
      "ancillaries": [
        {"name": "Internal-Form4b-Insulating-Boot", "role": "arc-isolation", "material": "GPO-3", "physical_params": {"thickness_mm": 4.0}},
      ],
    },
    {
      "slug": "elec-cable-tray-ladder",
      "name": "重型梯级式强电桥架 (600x150mm 热镀锌钢桥架 + 吊架)",
      "vendor": "TexSys-Electrical-PDK",
      "model_number": "TRAY-LADDER-600X150-HDG",
      "source": "IEC 61537 / NEMA VE-1 / GB/T 21762 重型梯级电缆桥架最大填充率与跨距荷载规范",
      "envelope_m": [3.00, 0.60, 0.15],
      "mass_kg": 29.5,
      "datum_ref": "DATUM-TRAY-SOFFIT",
      "electrical": {"max_fill_ratio": 0.40, "tray_width_mm": 600.0, "tray_depth_mm": 150.0, "usable_area_mm2": 84000.0},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-Steel-Ladder", "standard": "IEC 61537"},
      "ports": {"tray_in": _port("in", "ac-power"), "tray_out": _port("out", "ac-power")},
      "interfaces": {
        "tray_in": {"position_m": [0.0, 0.30, 0.075], "normal": [-1, 0, 0], "spec": "Splice plate inlet"},
        "tray_out": {"position_m": [3.0, 0.30, 0.075], "normal": [1, 0, 0], "spec": "Splice plate outlet"},
      },
      "properties": {"category": "cable-tray", "usable_area_mm2": 84000.0, "max_fill_ratio": 0.40},
      "parts": [
        {"id": "Ladder_Rail_And_Rungs", "role": "tray-body", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [3.00, 0.60, 0.15], "color": [0.60, 0.64, 0.68]},
      ],
      "layers": [
        {"name": "Hot-Dip-Galvanized-Coat", "role": "corrosion-pe", "thickness_mm": 0.085, "material": "Zinc-85um", "combustible_class": "A"},
      ],
      "tolerances": [
        {
          "chain_id": "tray-splice-span",
          "description": "Hanger rod centerlines vs tray splice expansion slot",
          "datum_ref": "DATUM-TRAY-SOFFIT",
          "contributors": [{"name": "Drilled-Anchor-Pitch", "nominal_mm": 0.0, "plus_mm": 4.0, "minus_mm": 4.0, "category": "erection"}],
          "compensation": {"mechanism": "Slotted C-channel trapeze", "plus_mm": 15.0, "minus_mm": 15.0},
        }
      ],
      "ancillaries": [
        {"name": "Equipotential-Bond-Jumper", "role": "pe-continuity", "material": "Tinned-Cu-Braid", "physical_params": {"section_mm2": 25.0}},
        {"name": "M10-Trapeze-Support-Kit", "role": "suspension", "material": "HDG-Steel", "physical_params": {"rated_load_kg_m": 120.0}},
      ],
    },
  ]


def generate_all(*, check: bool = False) -> int:
  defs = _module_defs()
  mismatches: list[str] = []

  for item in defs:
    slug = item["slug"]
    mod_dir = MODULES_ROOT / slug
    assets_dir = mod_dir / "assets"
    root_comp = _pascal_case(slug)
    sdl_filename = f"{slug}.sdl.json"
    env = item["envelope_m"]

    sdl_doc = {
      "schema_version": 2,
      "root": root_comp,
      "components": {
        root_comp: {
          "instances": {},
          "connections": [],
          "nets": {},
          "ports": item["ports"],
          "behavior": {
            "reference": "assets/behavior.json",
            "state": "known",
            "source": item["source"],
            "parameters": {
              "dry_mass_kg": {
                "value": item["mass_kg"],
                "unit": "kg",
                "state": "known",
                "source": item["source"],
              }
            },
          },
        }
      },
    }

    spec_doc = {
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": item["vendor"],
      "model_number": item["model_number"],
      "basis": item["source"],
      "envelope_m": env,
      "mass_kg": item["mass_kg"],
      "frame": {"origin": "module-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": item["interfaces"],
      "properties": item["properties"],
      "limitations": "经电气主接线/标准曲线核定（calibrated-reference）；施工图阶段须复核现场短路容量与敷设边界。",
    }

    behavior_doc = {
      "schema_version": 1,
      "model": f"{slug}-electrical-behavior",
      "category": item["properties"]["category"],
      "source": item["source"],
      **item["electrical"],
    }

    eng_geom_doc = {
      "schema_version": 1,
      "representation": "engineering_brep",
      "envelope_m": env,
      "datum_ref": item["datum_ref"],
      "parts": item["parts"],
      "layers": item["layers"],
      "tolerances": item["tolerances"],
    }

    sim_doc = build_power_simulation_doc(
      slug=slug,
      l0_metrics={"envelope_m": env, "mass_kg": item["mass_kg"], **item["electrical"]},
      l1_metrics={"short_circuit_and_ampacity": True, "envelope_m": env},
      l2_metrics={"tcc_and_arc_flash": True, "tolerance_verified": True},
      l3_constitutive={"solver": "external-em-thermal-fem", "skin_effect": True},
      ancillaries=item["ancillaries"],
      fire_resistance=item["fire"],
      electrical_params=item["electrical"],
    )

    lines = [
      "schema_version = 1",
      f"name = {toml_quote(item['name'])}",
      'version = "0.1.0"',
      f"entry = {toml_quote(sdl_filename)}",
      "",
      "[assets.visual]",
      'kind = "visual"',
      'path = "assets/visual.usda"',
      'source = "Derived from module SSOT (module.toml + SDL + specification.json)"',
      'fidelity = "4 visualPurpose variants (promo_mesh + engineeringValid=false) sublayering AIF metadata"',
      "",
      "[assets.engineering_geometry]",
      'kind = "engineering-geometry"',
      'path = "assets/geometry_engineering.json"',
      f"source = {toml_quote(item['source'])}",
      'fidelity = "Engineering B-rep parts, insulation/protective layer thicknesses, and tolerances"',
      "",
      "[assets.simulation]",
      'kind = "simulation"',
      'path = "assets/simulation.json"',
      f"source = {toml_quote(item['source'])}",
      'fidelity = "L0-L3 electrical/fire/containment simulation contract and ancillaries"',
      "",
      "[assets.payload_external]",
      'kind = "payload"',
      'path = "assets/payloads/external.usda"',
      'source = "Derived from module SSOT (module.toml + SDL + specification.json)"',
      'fidelity = "SimReady external visual shell payload (promo_mesh isolated)"',
      "",
      "[assets.payload_internal]",
      'kind = "payload"',
      'path = "assets/payloads/internal.usda"',
      f"source = {toml_quote(item['source'])}",
      'fidelity = "Engineering B-rep internal payload with part roles"',
      "",
      "[assets.properties_usd]",
      'kind = "properties"',
      f'path = {toml_quote(f"assets/{slug}_Properties.usda")}',
      'source = "Derived from module SSOT (module.toml + SDL + specification.json)"',
      'fidelity = "SimReady aif:core:* and aif:spec:* sublayer deterministically derived from SSOT"',
      "",
      "[assets.connection_points_usd]",
      'kind = "connection-points"',
      f'path = {toml_quote(f"assets/{slug}_ConnectionPoints.usda")}',
      'source = "Derived from module SSOT (module.toml + SDL + specification.json)"',
      'fidelity = "SimReady /Module/ConnectionPoints/* guide prims with texsys:normal"',
      "",
      "[assets.geometry]",
      'kind = "geometry"',
      'path = "assets/geometry.usda"',
      f"source = {toml_quote(item['source'])}",
      'fidelity = "Engineering B-rep USDA + /Module/Ports/* anchors"',
      "",
      "[assets.symbol]",
      'kind = "symbol"',
      'path = "assets/symbol.svg"',
      f"source = {toml_quote(item['source'])}",
      'fidelity = "Electrical functional schematic symbol with port anchors"',
      "",
      "[assets.specification]",
      'kind = "specification"',
      'path = "assets/specification.json"',
      f"source = {toml_quote(item['source'])}",
      'fidelity = "Calibrated electrical envelope, interface coordinates, and ratings"',
      "",
      "[assets.behavior]",
      'kind = "behavior"',
      'path = "assets/behavior.json"',
      f"source = {toml_quote(item['source'])}",
      'fidelity = "Steady-state electrical behavioral contract"',
      "",
    ]
    if item.get("tcc") is not None:
      lines.extend([
        "[assets.tcc]",
        'kind = "protection-curve"',
        'path = "assets/tcc.json"',
        f"source = {toml_quote(item['source'])}",
        'fidelity = "IEC/IEEE time-current protection tripping curve (I_ka, t_min_s, t_max_s)"',
        "",
      ])
    if item.get("liberty") is not None:
      lines.extend([
        "[assets.liberty]",
        'kind = "liberty"',
        'path = "assets/liberty.json"',
        f"source = {toml_quote(item['source'])}",
        'fidelity = "Calibrated 2D electrical thermal/derating/loss lookup table"',
        "",
      ])
    for pname in sorted(item["ports"]):
      lines.extend([
        f"[port_bindings.{pname}]",
        f"geometry = {toml_quote(f'/Module/Ports/{pname}')}",
        f"symbol = {toml_quote(f'port-{pname}')}",
        "",
      ])
    toml_text = "\n".join(lines)
    internal_usda = render_internal_payload_usda(eng_geom_doc)
    eng_usda = render_engineering_geometry_usda(slug, spec_doc, eng_geom_doc)

    ssot_files: dict[Path, str] = {
      mod_dir / sdl_filename: dump_json(sdl_doc),
      mod_dir / "module.toml": toml_text,
      assets_dir / "specification.json": dump_json(spec_doc),
      assets_dir / "behavior.json": dump_json(behavior_doc),
      assets_dir / "geometry_engineering.json": dump_json(eng_geom_doc),
      assets_dir / "simulation.json": dump_json(sim_doc),
      assets_dir / "payloads" / "internal.usda": internal_usda,
      assets_dir / "geometry.usda": eng_usda,
      assets_dir / "symbol.svg": _symbol_svg(slug, item["vendor"], item["ports"]),
    }
    if item.get("tcc") is not None:
      ssot_files[assets_dir / "tcc.json"] = dump_json(item["tcc"])
    if item.get("liberty") is not None:
      ssot_files[assets_dir / "liberty.json"] = dump_json(item["liberty"])

    if check:
      for target, content in ssot_files.items():
        if not target.is_file() or target.read_text(encoding="utf-8") != content:
          mismatches.append(str(target.relative_to(REPO_ROOT)))
      proj_chk = check_pdk_simready_projection(mod_dir, check_visual=True)
      if proj_chk["status"] != "pass":
        mismatches.extend(f"{slug}: {issue}" for issue in proj_chk["issues"])
      tier_res = inspect_three_tier_module(mod_dir)
      if not tier_res.get("three_tier_complete") or tier_res.get("status") != "pass":
        mismatches.append(f"{slug}: three-tier audit failed: {tier_res.get('issues')}")
    else:
      for target, content in ssot_files.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
      project_pdk_simready_surface(mod_dir, write=True, include_visual=True, update_manifest=False)

  if check:
    if mismatches:
      print("Electrical PDK drift detected:", file=sys.stderr)
      for msg in mismatches:
        print(f"  - {msg}", file=sys.stderr)
      return 1
    print(f"OK: all {len(defs)} electrical ancillary & substation modules match generator output.")
    return 0

  print(f"Generated {len(defs)} three-tier electrical ancillary & substation modules under {MODULES_ROOT}.")
  return 0


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--write", action="store_true", help="Write generated electrical PDK modules.")
  mode.add_argument("--check", action="store_true", help="Verify modules match generator.")
  args = parser.parse_args(argv)
  return generate_all(check=args.check)


if __name__ == "__main__":
  raise SystemExit(main())
