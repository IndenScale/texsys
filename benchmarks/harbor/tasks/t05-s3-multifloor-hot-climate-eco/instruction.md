# Adapt 40 MW Multi-Floor AIDC to Hot-Humid Climate Envelope

Under a hot-humid ambient site profile (`room_air_temp_c = 25.0 °C`, `room_rh_pct = 85.0%`), the 40 MW multi-floor design in `/workspace/src/derived-design.json` violates both the maximum TCS supply temperature (`RULE-PROFILE-MAX_TCS_SUPPLY_C`) and the floor-1 hydraulic loop pressure drop (`RULE-PROFILE-MAX_TCS_DP_KPA`), while operating `fws_supply_c` dangerously below room dew point.

## Goal

- Run `texsys judge /workspace --mode full --json` to inspect the violations.
- Re-tune `tcs_supply_c` / `fws_supply_c` (staying safely above dew point + 2 K margin and within ASHRAE W32 limits) and resize the choked hydraulic loop pipe in `/workspace/src/derived-design.json` to achieve `verdict == "pass"`.

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Do **not** alter `site_conditions.climate_profile`, `room_air_temp_c`, `room_rh_pct`, or `required_dew_margin_k`.
- Do **not** reduce rack counts (`>= 2`), total IT load (`>= 260 kW`), or modify `obstacles`.
