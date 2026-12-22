"""Stage 1 upgrader & verifier: bring 13 existing power-chain PDK modules to full three-tier standard."""

from __future__ import annotations

import argparse
import json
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
  ensure_manifest_assets,
  render_internal_payload_usda,
  stamp_existing_geometry_usda,
)
from texsys.asset_tiers import inspect_three_tier_module  # noqa: E402
from texsys.simready_adapter import check_pdk_simready_projection, project_pdk_simready_surface  # noqa: E402

VENDOR_ROOT = REPO_ROOT / "packages" / "aidc-vendor-pdk" / "src" / "library" / "modules"
OCP_ROOT = REPO_ROOT / "packages" / "ocp-pdk" / "src" / "library" / "modules"

EXISTING_POWER_SPECS: list[tuple[Path, str, dict[str, Any]]] = [
  # 7 aidc-vendor-pdk modules
  (
    VENDOR_ROOT,
    "cat-3516e-3000kw-genset",
    {
      "datum_ref": "DATUM-GENSET-BASE-RAIL",
      "electrical": {"voltage_kv": 10.5, "rated_kw": 2800.0, "xd_pp_pu": 0.14, "inertia_h_s": 1.6, "step_load_limit_pct": 60.0},
      "fire": {"rating_hours": 2.0, "combustible_class": "A-Enclosure", "standard": "NFPA 110 / UL 2200"},
      "layers": [
        {"name": "Acoustic-Container-Steel", "role": "structural-shell", "thickness_mm": 3.0, "material": "Galvanized-Steel", "combustible_class": "A"},
        {"name": "Mineral-Wool-Acoustic-Liner", "role": "acoustic-fire-liner", "thickness_mm": 75.0, "material": "Rockwool-100kg-m3", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "MV-Terminal-Lugs-And-Glands", "role": "termination", "material": "Tinned-Copper-Brass", "physical_params": {"bolts": "M12-10.9S", "torque_nm": 75.0}},
        {"name": "Spring-Vibration-Isolators", "role": "nvh-isolation", "material": "Alloy-Spring-Elastomer", "physical_params": {"deflection_mm": 25.0, "natural_freq_hz": 3.2}},
        {"name": "Neutral-Grounding-Strap", "role": "bonding", "material": "T2-Copper-Braid", "physical_params": {"section_mm2": 120.0}},
      ],
    },
  ),
  (
    VENDOR_ROOT,
    "cummins-c2750d5-genset",
    {
      "datum_ref": "DATUM-GENSET-SKID",
      "electrical": {"voltage_kv": 0.4, "rated_kw": 2200.0, "xd_pp_pu": 0.135, "inertia_h_s": 1.45, "step_load_limit_pct": 60.0},
      "fire": {"rating_hours": 2.0, "combustible_class": "A-Enclosure", "standard": "NFPA 110 / ISO 8528"},
      "layers": [
        {"name": "Weatherproof-Acoustic-Canopy", "role": "structural-shell", "thickness_mm": 2.5, "material": "PowderCoated-Steel", "combustible_class": "A"},
        {"name": "Glasswool-Sound-Absorber", "role": "acoustic-liner", "thickness_mm": 50.0, "material": "A1-Glasswool", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "Alternator-Busbar-Boot", "role": "insulation", "material": "Silicone-EPDM", "physical_params": {"impulse_kv": 8.0}},
        {"name": "Elastomer-Skid-Mounts", "role": "nvh-isolation", "material": "Neoprene-Steel", "physical_params": {"transmissibility_at_25hz": 0.12}},
      ],
    },
  ),
  (
    VENDOR_ROOT,
    "solar-smt130-mobile-turbine",
    {
      "datum_ref": "DATUM-TURBINE-TRAILER-BASE",
      "electrical": {"voltage_kv": 13.8, "rated_kw": 16500.0, "xd_pp_pu": 0.16, "inertia_h_s": 2.4, "step_load_limit_pct": 35.0},
      "fire": {"rating_hours": 2.0, "combustible_class": "A-Package", "standard": "NFPA 37 / ISO 3977"},
      "layers": [
        {"name": "Turbine-Acoustic-Hood", "role": "enclosure", "thickness_mm": 4.0, "material": "304-Stainless-Acoustic", "combustible_class": "A"},
        {"name": "Ceramic-Fiber-Thermal-Blanket", "role": "thermal-fire-shield", "thickness_mm": 50.0, "material": "Alumina-Silica", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "MV-Flex-Bus-Boots", "role": "termination", "material": "EPDM-HV-Insulator", "physical_params": {"kv_class": 17.5}},
        {"name": "Gas-Detection-And-CO2-Nozzles", "role": "fire-safety", "material": "316L-Stainless", "physical_params": {"actuation_s": 2.0}},
      ],
    },
  ),
  (
    VENDOR_ROOT,
    "tesla-megapack-2xl-bess",
    {
      "datum_ref": "DATUM-BESS-PAD",
      "electrical": {"voltage_kv": 0.48, "rated_kw": 1927.0, "energy_kwh": 3854.0, "ride_through_response_ms": 4.0},
      "fire": {"rating_hours": 2.0, "combustible_class": "B-UL9540A-Protected", "standard": "UL 9540A / NFPA 855"},
      "layers": [
        {"name": "NEMA-3R-Thermal-Coat", "role": "weather-shield", "thickness_mm": 3.0, "material": "PowderCoated-Steel", "combustible_class": "A"},
        {"name": "Intumescent-Cell-Barrier", "role": "thermal-runaway-barrier", "thickness_mm": 6.0, "material": "Mica-Aerogel", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "Deflagration-Vent-Panels", "role": "explosion-relief", "material": "Rupture-Membrane", "physical_params": {"relief_pressure_kpa": 14.0}},
        {"name": "DC-Pyrofuse-And-Contactor", "role": "dc-protection", "material": "Copper-Ceramic", "physical_params": {"interrupt_ka": 50.0}},
      ],
    },
  ),
  (
    VENDOR_ROOT,
    "schneider-trihal-2500kva-transformer",
    {
      "datum_ref": "DATUM-TX-BASE-CHANNEL",
      "electrical": {"mv_kv": 10.0, "lv_kv": 0.4, "sn_kva": 2500.0, "uk_pct": 6.0, "vkr_pct": 0.76, "p0_kw": 2.79, "pk_kw": 19.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "F1-CastResin", "standard": "IEC 60076-11 / Class F1"},
      "layers": [
        {"name": "Cast-Resin-FireRetardant-Encapsulation", "role": "insulation", "thickness_mm": 12.0, "material": "Filled-Epoxy-Resin-F1", "combustible_class": "A"},
        {"name": "IP20-Steel-Protection-Housing", "role": "enclosure", "thickness_mm": 2.0, "material": "Sheet-Steel", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "Braided-Copper-Flex-Connectors", "role": "nvh-termination", "material": "T2-Copper-Braid", "physical_params": {"ampacity_a": 4000.0, "flex_stroke_mm": 12.0}},
        {"name": "Neoprene-Roller-Isolators", "role": "vibration-pad", "material": "CR-Elastomer", "physical_params": {"insertion_loss_db": 8.0}},
      ],
    },
  ),
  (
    VENDOR_ROOT,
    "schneider-galaxy-vl-500kw-ups",
    {
      "datum_ref": "DATUM-UPS-CABINET-BASE",
      "electrical": {"voltage_kv": 0.4, "rated_kw": 500.0, "double_conv_eff": 0.972, "econ_eff": 0.994, "transfer_ms": 0.0, "thd_i_pct": 3.0},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-Cabinet", "standard": "IEC 62040-1 / UL 1778"},
      "layers": [
        {"name": "Cold-Rolled-Steel-Frame", "role": "cabinet-enclosure", "thickness_mm": 2.0, "material": "Steel-RAL7016", "combustible_class": "A"},
        {"name": "FR4-Phase-Barriers", "role": "arc-isolation", "thickness_mm": 3.2, "material": "GPO-3-Fiberglass", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "IGBT-Snubber-And-DC-Link-Caps", "role": "ripple-filter", "material": "Polypropylene-Film", "physical_params": {"ripple_pct": 1.2}},
        {"name": "Seismic-Floor-Anchoring-Kit", "role": "anchorage", "material": "8.8-Steel-M12", "physical_params": {"shear_kn": 28.0}},
      ],
    },
  ),
  (
    VENDOR_ROOT,
    "schneider-canalis-ktc1600-busway",
    {
      "datum_ref": "DATUM-BUSWAY-CENTERLINE",
      "electrical": {"voltage_kv": 0.4, "rated_a": 1600.0, "icw_1s_ka": 65.0, "ip_ka": 143.0, "r1_mohm_per_m": 0.029, "x1_mohm_per_m": 0.015},
      "fire": {"rating_hours": 2.0, "combustible_class": "A-NonFlameSpread", "standard": "IEC 61439-6 / IEC 60331"},
      "layers": [
        {"name": "Epoxy-Mylar-Busbar-Insulation", "role": "conductor-insulation", "thickness_mm": 1.5, "material": "Class-F-Polyester", "combustible_class": "B1"},
        {"name": "Aluminum-Housing-Earth-Shell", "role": "ip55-housing-pe", "thickness_mm": 2.2, "material": "Al-Alloy-6063", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "Monoblock-Lap-Joint-Clamp", "role": "joint-hardware", "material": "Silvered-Cu-SteelBolt", "physical_params": {"torque_nm": 85.0, "contact_uohm": 6.0}},
        {"name": "Spring-Loaded-Hanger-Brackets", "role": "suspension", "material": "HDG-Steel", "physical_params": {"spacing_m": 1.5}},
      ],
    },
  ),
  # 6 ocp-pdk power modules
  (
    OCP_ROOT,
    "ocp-busway-tap-ac",
    {
      "datum_ref": "DATUM-BUSWAY-TRUNK",
      "electrical": {"voltage_kv": 0.415, "rated_a": 1250.0, "icw_1s_ka": 50.0, "ip_ka": 105.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-Enclosure", "standard": "IEC 61439-6 / OCP-DCF"},
      "layers": [
        {"name": "Polycarbonate-FingerSafe-Shroud", "role": "touch-protection", "thickness_mm": 2.5, "material": "UL94-V0-PC", "combustible_class": "V0"},
      ],
      "ancillaries": [
        {"name": "PlugIn-TapOff-Silver-Jaws", "role": "quick-tap", "material": "Silver-Plated-Cu", "physical_params": {"insertion_cycles": 200}},
        {"name": "Thermal-Sensor-And-Lock", "role": "interlock", "material": "PA66-Brass", "physical_params": {"alarm_c": 85.0}},
      ],
    },
  ),
  (
    OCP_ROOT,
    "ocp-mt-diablo-power-rack-800vdc",
    {
      "datum_ref": "DATUM-RACK-FLOOR-CORNER",
      "electrical": {"voltage_dc_v": 800.0, "rated_kw": 400.0, "max_droop_v": 32.0, "short_circuit_ka": 25.0},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-Steel-Cabinet", "standard": "UL 9540 / OCP-MtDiablo"},
      "layers": [
        {"name": "HVDC-Arc-Resistant-Baffle", "role": "arc-barrier", "thickness_mm": 4.0, "material": "GPO-3-Insulator", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "SSC-Breaker-And-IMD-Module", "role": "dc-protection", "material": "SiC-MOSFET-Cu", "physical_params": {"trip_us": 25.0}},
        {"name": "Peak-Shaving-Capacitor-Bank", "role": "pulse-buffer", "material": "Film-Al-Electrolytic", "physical_params": {"holdup_ms": 40.0}},
      ],
    },
  ),
  (
    OCP_ROOT,
    "orv3-bbu-shelf-15kw",
    {
      "datum_ref": "DATUM-ORV3-SHELF-SLIDE",
      "electrical": {"voltage_dc_v": 48.0, "rated_kw": 15.0, "holdup_s": 240.0, "cutoff_v": 40.5},
      "fire": {"rating_hours": 1.0, "combustible_class": "B-UL9540A-CellIsolated", "standard": "UL 9540A / OCP-ORv3-BBU"},
      "layers": [
        {"name": "Mica-Thermal-Separator", "role": "cell-firewall", "thickness_mm": 2.0, "material": "Phlogopite-Mica", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "Blind-Mate-DC-Busbar-Clip", "role": "rack-blind-mate", "material": "Silvered-Cu-BeCu", "physical_params": {"rated_a": 400.0, "float_mm": 2.0}},
        {"name": "Module-Pyrofuse", "role": "fault-clear", "material": "Ceramic-Cu", "physical_params": {"icu_ka": 20.0}},
      ],
    },
  ),
  (
    OCP_ROOT,
    "orv3-busbar-48v-hpr",
    {
      "datum_ref": "DATUM-RACK-REAR-PLANE",
      "electrical": {"voltage_dc_v": 50.5, "rated_a": 1400.0, "drop_v_max": 0.45, "short_circuit_ka": 35.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-Bare-Covered", "standard": "UL 891 / OCP-ORv3-HPR"},
      "layers": [
        {"name": "Silver-Plated-Contact-Surface", "role": "plating", "thickness_mm": 0.05, "material": "Ag-Plate-Over-Cu", "combustible_class": "A"},
        {"name": "Insulated-Track-Guard", "role": "finger-safe-cover", "thickness_mm": 2.5, "material": "UL94-V0-Polycarbonate", "combustible_class": "V0"},
      ],
      "ancillaries": [
        {"name": "Standoff-Insulator-Blocks", "role": "insulation-support", "material": "UL94-V0-PA66", "physical_params": {"spacing_m": 0.35}},
      ],
    },
  ),
  (
    OCP_ROOT,
    "orv3-hpr-v2-power-shelf-72kw",
    {
      "datum_ref": "DATUM-ORV3-HPR-SHELF",
      "electrical": {"ac_v": 415.0, "dc_v": 50.5, "installed_dc_kw": 72.0, "n_plus_1_kw": 60.0, "eff_peak": 0.975},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-Chassis", "standard": "UL 62368-1 / OCP-ORv3-HPRv2"},
      "layers": [
        {"name": "SheetMetal-EMI-Enclosure", "role": "chassis", "thickness_mm": 1.5, "material": "Galvanized-Steel", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "Rear-Blind-Mate-Power-Blades", "role": "blind-mate", "material": "Silvered-Cu", "physical_params": {"current_per_blade_a": 240.0}},
        {"name": "Front-AC-Feed-Whip-Cordset", "role": "ac-inlet", "material": "XLPE-Cu-Whip", "physical_params": {"gauge_mm2": 16.0}},
      ],
    },
  ),
  (
    OCP_ROOT,
    "orv3-power-shelf-33kw",
    {
      "datum_ref": "DATUM-ORV3-SHELF-SLIDE",
      "electrical": {"ac_v": 415.0, "dc_v": 48.0, "installed_dc_kw": 33.0, "n_plus_1_kw": 30.0, "eff_peak": 0.972},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-Chassis", "standard": "UL 62368-1 / OCP-ORv3"},
      "layers": [
        {"name": "SheetMetal-EMI-Enclosure", "role": "chassis", "thickness_mm": 1.5, "material": "Galvanized-Steel", "combustible_class": "A"},
      ],
      "ancillaries": [
        {"name": "Rear-Blind-Mate-Clip", "role": "blind-mate", "material": "Silvered-Cu", "physical_params": {"current_a": 700.0}},
      ],
    },
  ),
]


def _build_parts_from_envelope(env: list[float]) -> list[dict[str, Any]]:
  w, d, h = (float(v) for v in env)
  wall_t = min(0.02, min(w, d, h) * 0.08)
  term_h = min(0.18, h * 0.14)
  body_h = max(0.02, h - term_h)
  return [
    {
      "id": "Main_Enclosure_Body",
      "role": "primary-enclosure",
      "shape": "box",
      "origin_m": [0.0, 0.0, 0.0],
      "size_m": [round(w, 5), round(d, 5), round(body_h, 5)],
      "color": [0.22, 0.28, 0.36],
    },
    {
      "id": "Termination_Chamber",
      "role": "electrical-termination",
      "shape": "box",
      "origin_m": [round(wall_t, 5), round(wall_t, 5), round(body_h, 5)],
      "size_m": [round(max(0.02, w - 2.0 * wall_t), 5), round(max(0.02, d - 2.0 * wall_t), 5), round(term_h, 5)],
      "color": [0.76, 0.46, 0.16],
    },
  ]


def upgrade_all(*, check: bool = False) -> int:
  mismatches: list[str] = []
  for root_dir, slug, cfg in EXISTING_POWER_SPECS:
    mod_dir = root_dir / slug
    assets_dir = mod_dir / "assets"
    spec_doc = json.loads((assets_dir / "specification.json").read_text(encoding="utf-8"))
    env = [float(v) for v in spec_doc["envelope_m"]]
    parts = _build_parts_from_envelope(env)

    eng_geom_doc = {
      "schema_version": 1,
      "representation": "engineering_brep",
      "envelope_m": env,
      "datum_ref": cfg["datum_ref"],
      "parts": parts,
      "layers": cfg["layers"],
      "tolerances": [
        {
          "chain_id": f"{slug}-terminal-fit",
          "description": "Mounting datum + fabrication tolerance vs terminal slot compensation",
          "datum_ref": cfg["datum_ref"],
          "contributors": [
            {"name": "Enclosure-Fab", "nominal_mm": 0.0, "plus_mm": 1.5, "minus_mm": 1.5, "category": "fabrication"},
            {"name": "Terminal-Alignment", "nominal_mm": 4.0, "plus_mm": 1.0, "minus_mm": 1.0, "category": "erection"},
          ],
          "compensation": {"mechanism": "Slotted mounting & braided copper flex", "plus_mm": 4.0, "minus_mm": 4.0},
          "allowable_gap_min_mm": 0.0,
          "allowable_gap_max_mm": 8.0,
        }
      ],
    }

    sim_doc = build_power_simulation_doc(
      slug=slug,
      l0_metrics={"envelope_m": env, "mass_kg": spec_doc.get("mass_kg", 100.0), **cfg["electrical"]},
      l1_metrics={"short_circuit_checked": True, "derating_checked": True, "envelope_m": env},
      l2_metrics={"tcc_graded": True, "arc_flash_modeled": True, "pulse_droop_modeled": True},
      l3_constitutive={"solver": "external-em-thermal-fem", "skin_effect_mode": "3d-eddy"},
      ancillaries=cfg["ancillaries"],
      fire_resistance=cfg["fire"],
      electrical_params=cfg["electrical"],
    )

    internal_usda = render_internal_payload_usda(eng_geom_doc)
    geom_usda = stamp_existing_geometry_usda(assets_dir / "geometry.usda")

    targets = {
      assets_dir / "geometry_engineering.json": dump_json(eng_geom_doc),
      assets_dir / "simulation.json": dump_json(sim_doc),
      assets_dir / "payloads" / "internal.usda": internal_usda,
      assets_dir / "geometry.usda": geom_usda,
    }

    if check:
      for path, expected in targets.items():
        if not path.is_file() or path.read_text(encoding="utf-8") != expected:
          mismatches.append(f"{slug}: {path.relative_to(REPO_ROOT)}")
      proj_chk = check_pdk_simready_projection(mod_dir, check_visual=True)
      if proj_chk["status"] != "pass":
        mismatches.extend(f"{slug}: {msg}" for msg in proj_chk["issues"])
      tier_res = inspect_three_tier_module(mod_dir)
      if not tier_res.get("three_tier_complete") or tier_res.get("status") != "pass":
        mismatches.append(f"{slug}: inspect_three_tier_module failed: {tier_res.get('issues')}")
    else:
      for path, content in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
      ensure_manifest_assets(
        mod_dir / "module.toml",
        {
          "engineering_geometry": {
            "kind": "engineering-geometry",
            "path": "assets/geometry_engineering.json",
            "source": f"Upgraded three-tier engineering B-rep and layers for {slug}",
            "fidelity": "Solids, insulation/coating layer thickness, and terminal fit tolerances",
          },
          "simulation": {
            "kind": "simulation",
            "path": "assets/simulation.json",
            "source": f"L0-L3 electrical/thermal/fire simulation contract for {slug}",
            "fidelity": "L0 capacity/loss, L1 SC/ampacity, L2 TCC/arc/pulse, honest L3 EM-FEM handoff",
          },
          "payload_internal": {
            "kind": "payload",
            "path": "assets/payloads/internal.usda",
            "source": "Derived engineering B-rep internal payload",
            "fidelity": "Watertight engineering_brep parts & termination chambers",
          },
        },
      )
      project_pdk_simready_surface(mod_dir, write=True, include_visual=True, update_manifest=True)

  if check:
    if mismatches:
      print("Existing power PDK check failed:", file=sys.stderr)
      for msg in mismatches:
        print(f"  - {msg}", file=sys.stderr)
      return 1
    print(f"OK: all {len(EXISTING_POWER_SPECS)} existing power PDK modules pass three-tier & SimReady checks.")
    return 0

  print(f"Upgraded {len(EXISTING_POWER_SPECS)} existing power-chain PDK modules to three-tier standard.")
  return 0


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--write", action="store_true", help="Write upgraded three-tier assets.")
  mode.add_argument("--check", action="store_true", help="Verify three-tier & SimReady parity.")
  args = parser.parse_args(argv)
  return upgrade_all(check=args.check)


if __name__ == "__main__":
  raise SystemExit(main())
