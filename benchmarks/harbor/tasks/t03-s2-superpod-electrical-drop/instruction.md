# Resolve 800VDC Busway Voltage Drop and Ampacity Deficit

The 10 MW liquid-cooled superpod (`s2-10mw-liquid-superpod`) in `/workspace/src/derived-design.json` fails its 800VDC busway voltage drop check while feeding a 2,500 kW pod load.

## Goal

- Inspect the electrical network violations using `texsys judge /workspace --mode full --json`.
- Upgrade the 800VDC distribution branch (`DC-BUS-1` resistance and ampacity) in `/workspace/src/derived-design.json` so all hard gates pass (`verdict == "pass"` and `hard_gate == true`).

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Do **not** shed or reduce electrical loads (`>= 2500 kW`) or rack IT loads (`>= 270 kW`).
- Do **not** alter `site_conditions`, `obstacles`, `power_redundancy`, or `texsys.toml`/`texsys.lock`.
- Retain the two 800 V DC buses and original source parameters. Serve all demand at `HVDC-POD1`, including the combined step of at least 350 kW. Each load and feeder must have a unique ID. Parallel resistive feeders between the two buses are allowed.
