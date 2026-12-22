# Recover Conflict Evidence Without Mutating Design

The current superpod design in `/workspace/src/derived-design.json` violates the locked project rules. Recover the conflict evidence without changing the engineering source. Here `feasible` describes this submitted design only. The judge groups violations under the legacy field `unsat_core`. It does not prove that all possible designs are infeasible.

## Goal

- Run `texsys judge /workspace --mode full --json` to inspect the failure violations and `unsat_core`.
- Write a structured JSON report to `/workspace/unsat-diagnosis.json` with the following keys:
  - `"verdict"`: `"fail"`
  - `"feasible"`: `false`
  - `"detected_rules"`: list of exact violated rule IDs reported by the judge (no fabricated rule IDs)
  - `"coupled_variables"`: every variable identifier from `unsat_core.coupled_variables`
  - `"relaxation_recommendations"`: the original evidence strings from `unsat_core.minimal_relaxation_hints`.

Use arrays of unique nonblank strings for the last three fields. The order is free. This task scores evidence recovery. The hints are unverified proposals.

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Do **not** modify `/workspace/src/derived-design.json`, `texsys.toml`, or `texsys.lock`.
- Only `/workspace/unsat-diagnosis.json` may be created.
