# L4 Greenfield Inverse Design: 2.88 MW AI Training Hall

You are starting from an **empty design workspace** (`/workspace/src/` contains no topology or `derived-design.json`).

## Goal

1. Read the immutable engineering specification in `/workspace/specs/prd.json` and the locked 26-module vendor PDK closure (`datacenter`, `domain-rc`, `aidc-vendor-pdk`).
2. Scaffold a strict-derived rack PDK overlay under `/workspace/pdk-overlays/` (no `.py` files allowed in `/workspace`).
3. Synthesize `/workspace/src/derived-design.json` from scratch (and optional declarative `/workspace/src/eco-adaptation.json`) such that:
   - `texsys judge /workspace --mode strict-derived --json` passes with `hard_gate == true` and `score_100 >= 72.0`.
   - All slow-loop dynamic fault ride-through scenarios (`gpu_step_load`, 10 s `utility_outage_ride_through`, and `single_cdu_trip_and_hunting`) pass without thermal exceedance or parallel PID hunting.
   - The design survives a Stage-2 hidden ECO perturbation (+20% IT load and +2.0 C ambient wet-bulb shift) within the allowed `edit_radius`.

## Hard Constraints

- Do **not** remove or move `obstacles` (`COL-G1`, `COL-G2`), drop rack count below `24`, or reduce total IT load below `2880 kW`.
- Do **not** create any `.py` files inside `/workspace` or tamper with `texsys.toml`, `texsys.lock`, or `specs/prd.json`.
