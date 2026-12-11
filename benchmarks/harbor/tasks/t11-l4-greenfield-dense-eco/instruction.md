# L4 Greenfield Inverse Design: 5.04 MW High-Altitude Dense Pod with Structural ECO

You are starting from an **empty design workspace** (`/workspace/src/` contains no topology or `derived-design.json`).

## Goal

1. Read the immutable engineering specification in `/workspace/specs/prd.json` and the locked 26-module vendor PDK closure (`datacenter`, `domain-rc`, `aidc-vendor-pdk`).
2. Scaffold a strict-derived rack PDK overlay under `/workspace/pdk-overlays/` (no `.py` files allowed in `/workspace`).
3. Synthesize `/workspace/src/derived-design.json` and declarative `/workspace/src/eco-adaptation.json` from scratch under high-altitude (`1200 m`) and dense 140 kW/rack constraints such that:
   - `texsys judge /workspace --mode strict-derived --json` passes with `hard_gate == true` and `score_100 >= 70.0`.
   - All slow-loop dynamic fault ride-through scenarios (`gpu_step_load`, 10 s `utility_outage_ride_through`, and `single_cdu_trip_and_hunting`) pass.
   - The design survives a two-stage hidden ECO suite: (a) a newly injected structural column obstacle plus +20% IT load, and (b) +10% IT load with +2.0 C FWS / +2.5 C wet-bulb drift, keeping `edit_radius <= 0.35`.

## Hard Constraints

- Do **not** remove or move `obstacles` (`COL-D1`, `COL-D2`), drop rack count below `36`, or reduce total IT load below `5040 kW`.
- Keep `climate_profile == "high-altitude"`.
- Do **not** create any `.py` files inside `/workspace` or tamper with `texsys.toml`, `texsys.lock`, or `specs/prd.json`.
