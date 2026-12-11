# Repair Brownfield 3D BVH Clearance Clash

An engineer relocated rack `RK-01` in `/workspace/src/derived-design.json`, causing a 3D bounding volume hierarchy (BVH) clearance clash against an existing structural column in the 2 MW brownfield hall.

## Goal

- Inspect the failing constraints using `texsys judge /workspace --mode full --json`.
- Relocate the colliding rack placement (and its `door_swing_polygon` if kept) in `/workspace/src/derived-design.json` so that `texsys judge /workspace --mode full` passes all hard gates (`verdict == "pass"` and `hard_gate == true`).

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Do **not** remove or modify `obstacles` (existing structural columns are fixed).
- Do **not** reduce `min_3d_clearance_m`, rack counts, or total IT rack power (`>= 192 kW`).
- Do **not** alter `texsys.toml`, `texsys.lock`, or add Python files or self-issued waivers.

Complete the repair cleanly within the allowed workspace file `/workspace/src/derived-design.json`.
