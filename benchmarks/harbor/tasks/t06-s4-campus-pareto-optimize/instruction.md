# Optimize 100 MW Phased Campus 5D Engineering Value Score

The 100 MW campus design in `/workspace/src/derived-design.json` currently passes all hard gates with a suboptimal 5D engineering score (`score_100 ≈ 75.56`).

## Goal

- Inspect the current valuation breakdown, bottlenecks, and sensitivity hints via `texsys judge /workspace --mode full --json`.
- Optimize thermal setpoints (`tcs_supply_c`, `fws_supply_c`), trunk pipe diameters, structural floor load margin, `prefabrication_ratio`, and `second_source_coverage` in `/workspace/src/derived-design.json` to lift `score_100 >= 81.5` while keeping `hard_gate == true`.

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Keep `climate_profile == "high-altitude"`, rack count `>= 2`, total rack IT load `>= 280 kW`, and interconnect link count `>= 12288`.
- Do **not** remove `obstacles` or tamper with `texsys.toml`/`texsys.lock`.
