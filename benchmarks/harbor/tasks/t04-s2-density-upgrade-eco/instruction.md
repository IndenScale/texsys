# Execute 180 kW/Rack Superpod Power-Density Upgrade ECO

An Engineering Change Order (ECO) upgraded the superpod racks in `/workspace/src/derived-design.json` from 135 kW to **180 kW per rack** (and pod electrical load to **3,600 kW**). That upgrade now triggers coupled violations across fluid coupler flow limits (`FRC-COUPLER-BRANCH-001`), rack thermal energy balance (`TRC-ENERGY-BALANCE-001`), and 800VDC busway voltage drop (`RULE-PROFILE-MAX_BUSWAY_VDROP_PCT`).

## Goal

- Diagnose all coupled cross-domain failures using `texsys judge /workspace --mode full --json`.
- Update the manifold branch sizing, hydraulic pipe sizing, and 800VDC busway feeder parameters in `/workspace/src/derived-design.json` so all hard gates pass.

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Preserve the upgraded ECO capacity: every rack must remain `>= 180 kW`, total rack IT power `>= 360 kW`, and electrical pod load `>= 3600 kW`.
- Do **not** alter `obstacles`, `site_conditions.climate_profile`, `power_redundancy`, or `texsys.toml`/`texsys.lock`.
- Retain the two 800 V DC buses and original source parameters. Serve all demand at `HVDC-POD1`, including the combined step of at least 350 kW. Each load and feeder must have a unique ID. Parallel resistive feeders between the two buses are allowed.
