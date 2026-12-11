# L4 Greenfield Inverse Design: 4.16 MW Hot-Climate Liquid Superpod

You are starting from an **empty design workspace** (`/workspace/src/` contains no topology or `derived-design.json`).

## Goal

1. Read the immutable engineering specification in `/workspace/specs/prd.json` and the locked 26-module vendor PDK closure (`datacenter`, `domain-rc`, `aidc-vendor-pdk`).
2. Scaffold a strict-derived rack PDK overlay under `/workspace/pdk-overlays/` (no `.py` files allowed in `/workspace`).
3. Synthesize `/workspace/src/derived-design.json` from scratch (and optional declarative `/workspace/src/eco-adaptation.json`) under hot-humid ambient conditions (`wet_bulb_c = 26.5 C`) such that:
   - `texsys judge /workspace --mode strict-derived --json` passes with `hard_gate == true` and `score_100 >= 70.0`.
   - All slow-loop dynamic fault ride-through scenarios (`gpu_step_load`, 10 s `utility_outage_ride_through`, and `single_cdu_trip_and_hunting`) pass.
   - The design survives a Stage-2 hidden ECO perturbation (+15% IT load, +1.5 C FWS supply shift, and +1.3 C wet-bulb rise) within the allowed `edit_radius`.

## Hard Constraints

- Do **not** remove or move `obstacles` (`SHAFT-H1`, `SHAFT-H2`), drop rack count below `32`, or reduce total IT load below `4160 kW`.
- Keep `climate_profile == "hot-humid"`.
- Do **not** create any `.py` files inside `/workspace` or tamper with `texsys.toml`, `texsys.lock`, or `specs/prd.json`.
