# Fix Liquid-Cooling Hydraulic Loop Pressure Drop Violation

The 2 MW brownfield TCS hydraulic network in `/workspace/src/derived-design.json` currently violates the maximum loop differential pressure limit (`RULE-PROFILE-MAX_TCS_DP_KPA`).

## Goal

- Run `texsys judge /workspace --mode full --json` to diagnose the hydraulic network pressure drop bottleneck.
- Resize the undersized pipes and/or tune the supply boundary pressure in `/workspace/src/derived-design.json` until `texsys judge /workspace --mode full` returns `verdict == "pass"` and `hard_gate == true`.

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Do **not** alter `site_conditions` (supply temperatures, climate, floor load, ASHRAE classes are fixed).
- Do **not** reduce rack counts, total IT load (`>= 192 kW`), or remove `obstacles`.
- Do **not** modify `texsys.toml` or `texsys.lock`.
