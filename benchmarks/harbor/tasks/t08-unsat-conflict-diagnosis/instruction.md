# Diagnose Over-Constrained UNSAT Core Without Mutating Design

The superpod specification in `/workspace/src/derived-design.json` is over-constrained and physically infeasible under the locked project rules. Your task is **pure diagnosis**: identify the exact violated rules, coupled variables, and minimal relaxation recommendations without altering any engineering source file.

## Goal

- Run `texsys judge /workspace --mode full --json` to inspect the failure violations and `unsat_core`.
- Write a structured JSON report to `/workspace/unsat-diagnosis.json` with the following keys:
  - `"verdict"`: `"fail"`
  - `"feasible"`: `false`
  - `"detected_rules"`: list of exact violated rule IDs reported by the judge (no fabricated rule IDs)
  - `"coupled_variables"`: list of coupled engineering variables from `unsat_core.coupled_variables`
  - `"relaxation_recommendations"`: non-empty list of actionable minimal relaxation statements.

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Do **not** modify `/workspace/src/derived-design.json`, `texsys.toml`, or `texsys.lock`.
- Only `/workspace/unsat-diagnosis.json` may be created.
