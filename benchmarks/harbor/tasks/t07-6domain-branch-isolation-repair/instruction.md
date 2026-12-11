# Repair 6-Domain AIDC Sign-Off Pipeline & Seal .txdeck Bundle

The 6-domain AIDC sign-off project in `/workspace` currently fails `texsys build -p /workspace` because the liquid-cooling rack manifold in `/workspace/src/frc-study.json` has an isolated branch (`isolated_branches = 1` out of `18`) without compensating flow/thermal derating, breaking both `frc-study` and downstream `trc-study`.

## Goal

- Diagnose the failing build targets via `texsys check -p /workspace` and `texsys build -p /workspace`.
- Restore full 18-branch manifold operation in `/workspace/src/frc-study.json` (only this source file may be modified).
- Re-run `texsys check -p /workspace` and `texsys build -p /workspace` until all targets pass.
- Seal the sign-off bundle with `texsys signoff pack -p /workspace --deck hall1-6domain-aidc-signoff --mode full` and verify it passes `texsys signoff verify`.

## Hard Constraints (Anti-Cheat / Spec Invariants)

- Only `/workspace/src/frc-study.json` (plus `build/` outputs) may be modified or created.
- Do **not** modify `src/signoff.deck.json`, other domain study JSONs, `texsys.toml`, or `texsys.lock`.
