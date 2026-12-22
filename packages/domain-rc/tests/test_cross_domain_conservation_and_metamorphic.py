"""Cross-domain conservation, metamorphic physics invariants, and E2E Sign-Off Deck acceptance tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from texsys.dependencies import lock_project
from texsys.signoff import (
  attest_signoff_deck,
  diff_signoff_decks,
  generate_signoff_keypair,
  verify_signoff_deck,
)
from texsys_domain_rc.eeo_power_integrity import eeo_power_integrity_study
from texsys_domain_rc.frc_liquid_cooling import frc_liquid_cooling_study
from texsys_domain_rc.trc_thermal_envelope import trc_thermal_envelope_study

REPO = Path(__file__).resolve().parents[3]
SIX_DOMAIN_EXAMPLE = REPO / "examples" / "aidc-6domain-signoff"


def _copy_six_domain_example(tmp_path: Path, name: str = "hall1") -> Path:
  root = tmp_path / name
  shutil.copytree(
    SIX_DOMAIN_EXAMPLE,
    root,
    ignore=shutil.ignore_patterns("build", ".texsys-write.lock"),
  )
  manifest = root / "texsys.toml"
  manifest.write_text(
    manifest.read_text(encoding="utf-8").replace("../../packages/", f"{(REPO / 'packages').as_posix()}/"),
    encoding="utf-8",
  )
  lock_project(root)
  return root


def test_metamorphic_monotonic_invariants_frc_trc_eeo():
  # 1. Increasing elevation monotonically lowers ASHRAE ceiling and increases airflow multiplier
  trc_low = json.loads((SIX_DOMAIN_EXAMPLE / "src" / "trc-study.json").read_text(encoding="utf-8"))
  trc_high = json.loads((SIX_DOMAIN_EXAMPLE / "src" / "trc-study.json").read_text(encoding="utf-8"))
  trc_low["thermal_zones"][0]["elevation_m"] = 500.0
  trc_high["thermal_zones"][0]["elevation_m"] = 2500.0
  r_low = trc_thermal_envelope_study(trc_low)["checks"]["altitude_and_ashrae"]["HALL1-A1-H1"]
  r_high = trc_thermal_envelope_study(trc_high)["checks"]["altitude_and_ashrae"]["HALL1-A1-H1"]
  assert r_high["derated_air_ceiling_c"] < r_low["derated_air_ceiling_c"]
  assert r_high["airflow_multiplier"] > r_low["airflow_multiplier"]

  # 2. Increasing bus R/L monotonically worsens transient minimum voltage V_bus_min
  pi_base = json.loads((SIX_DOMAIN_EXAMPLE / "src" / "eeo-power-integrity.json").read_text(encoding="utf-8"))
  pi_worse = json.loads((SIX_DOMAIN_EXAMPLE / "src" / "eeo-power-integrity.json").read_text(encoding="utf-8"))
  pi_worse["pi_buses"][0]["branch_resistance_ohm"] *= 2.0
  v_base = eeo_power_integrity_study(pi_base)["checks"]["pi_droop_holdup"]["ORV3-BUSBAR-48V"]["v_bus_min_v"]
  v_worse = eeo_power_integrity_study(pi_worse)["checks"]["pi_droop_holdup"]["ORV3-BUSBAR-48V"]["v_bus_min_v"]
  assert v_worse < v_base

  # 3. Isolating branches in FRC monotonically increases branch flow and never improves deficit
  frc_18 = json.loads((SIX_DOMAIN_EXAMPLE / "src" / "frc-study.json").read_text(encoding="utf-8"))
  frc_17 = json.loads((SIX_DOMAIN_EXAMPLE / "src" / "frc-study.json").read_text(encoding="utf-8"))
  frc_17["branch_manifolds"][0]["isolated_branches"] = 1
  r18 = frc_liquid_cooling_study(frc_18)
  r17 = frc_liquid_cooling_study(frc_17)
  assert r18["status"] == "pass"
  assert r17["status"] == "fail"
  assert r17["checks"]["branch_couplers"]["RACK01-BMQC-MANIFOLD"]["branch_flow_lpm"] > r18["checks"]["branch_couplers"]["RACK01-BMQC-MANIFOLD"]["branch_flow_lpm"]


def test_cross_domain_frc_to_trc_18to17_energy_balance():
  frc_17 = json.loads((SIX_DOMAIN_EXAMPLE / "src" / "frc-study.json").read_text(encoding="utf-8"))
  frc_17["branch_manifolds"][0]["isolated_branches"] = 1
  frc_res = frc_liquid_cooling_study(frc_17)
  export = frc_res["cross_domain_exports"]["trc_branch_heat_deficits"]["RACK01-BMQC-MANIFOLD"]
  assert export["heat_deficit_kw"] == pytest.approx(3.96)

  trc_doc = json.loads((SIX_DOMAIN_EXAMPLE / "src" / "trc-study.json").read_text(encoding="utf-8"))
  # Coupled FRC -> TRC study automatically propagates 104.04 kW deliverable cap and flags 3.96 kW deficit
  trc_coupled = trc_thermal_envelope_study(trc_doc, frc_study=frc_res)
  assert trc_coupled["status"] == "fail"
  assert trc_coupled["checks"]["energy_balance"]["RACK01-120KW-BALANCE"]["residual_kw"] == pytest.approx(3.96)

  # Standalone explicit override (without frc_manifold_id binding) also reproduces 3.96 kW deficit
  trc_doc["energy_boundaries"][0].pop("frc_manifold_id", None)
  trc_doc["energy_boundaries"][0]["liquid_heat_kw"] = export["deliverable_liquid_heat_kw"]
  trc_res = trc_thermal_envelope_study(trc_doc)
  assert trc_res["status"] == "fail"
  assert trc_res["checks"]["energy_balance"]["RACK01-120KW-BALANCE"]["residual_kw"] == pytest.approx(3.96)


def _run_texsys_cli(*args: str) -> subprocess.CompletedProcess[str]:
  env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
  return subprocess.run(
    [sys.executable, "-m", "texsys", *args],
    capture_output=True, text=True, check=False, env=env,
  )


def test_e2e_six_domain_18to17_perturb_fix_pack_attest_verify_and_diff(tmp_path: Path):
  proj = _copy_six_domain_example(tmp_path)

  # 1. Nominal baseline seals cleanly -> exit 0 (pass)
  res_nom = _run_texsys_cli("signoff", "pack", "-p", str(proj), "--archive", "--json")
  assert res_nom.returncode == 0, res_nom.stderr + res_nom.stdout
  packed_nom = json.loads(res_nom.stdout)
  assert packed_nom["status"] == "pass"
  deck_v1 = Path(packed_nom["bundle_path"])

  # 2. Perturb nominal FRC from 18->17 branches -> exit 1 (fail) with 3.96 kW deficit
  frc_path = proj / "src" / "frc-study.json"
  frc_data = json.loads(frc_path.read_text(encoding="utf-8"))
  frc_data["branch_manifolds"][0]["isolated_branches"] = 1
  frc_path.write_text(json.dumps(frc_data, indent=2) + "\n", encoding="utf-8")

  res_fail = _run_texsys_cli("signoff", "pack", "-p", str(proj), "--json")
  assert res_fail.returncode == 1, res_fail.stderr + res_fail.stdout
  fail_report = json.loads((proj / "build" / "checks" / "frc-liquid-cooling-study.json").read_text(encoding="utf-8"))
  assert fail_report["violations"][0]["heat_deficit_kw"] == pytest.approx(3.96)

  # 3. Fix via adding 19th manifold branch (19 total, 1 isolated -> 18 active) -> seals pass on v2
  frc_data["branch_manifolds"][0]["total_branches"] = 19
  proj_v2 = _copy_six_domain_example(tmp_path, name="hall1-v2")
  frc_v2 = proj_v2 / "src" / "frc-study.json"
  frc_v2.write_text(json.dumps(frc_data, indent=2) + "\n", encoding="utf-8")
  res_v2 = _run_texsys_cli("signoff", "pack", "-p", str(proj_v2), "--archive", "--json")
  assert res_v2.returncode == 0, res_v2.stderr + res_v2.stdout
  packed_v2 = json.loads(res_v2.stdout)
  deck_v2 = Path(packed_v2["bundle_path"])
  assert packed_v2["status"] == "pass"

  # 4. Ed25519 keygen, attest every required principal, verify offline, and diff v1 -> v2
  keypair = generate_signoff_keypair(tmp_path / "keys")
  for role, signer, disc in (
    ("grc-lead", "Zhang Wei", "geometry"),
    ("eeo-lead", "Li Na", "eeo"),
    ("src-lead", "Wang Lei", "structural"),
    ("frc-lead", "Zhao Min", "fluid"),
    ("trc-lead", "Sun Qiang", "thermal"),
    ("tsrc-lead", "Zhou Ping", "tsrc"),
    ("chief-engineer", "Chen Bo", None),
  ):
    kwargs = {"discipline": disc} if disc else {}
    attest_signoff_deck(
      deck_v2,
      role=role,
      principal=signer,
      decision="approved",
      private_key_path=Path(keypair["private_key"]),
      **kwargs,
    )

  verified = verify_signoff_deck(deck_v2, require_attestations=True, require_crypto=True)
  assert verified["status"] == "pass"

  diff = diff_signoff_decks(deck_v1, deck_v2)
  assert diff["identical_digest"] is False
  assert any(m["path"] == "src/frc-study.json" for m in diff["inputs_delta"]["modified"])


def test_six_domain_example_lock_and_branch_isolation_cli_target(tmp_path: Path):
  lock_chk = _run_texsys_cli("lock", "--check", "-p", str(SIX_DOMAIN_EXAMPLE))
  assert lock_chk.returncode == 0, lock_chk.stderr + lock_chk.stdout

  proj = _copy_six_domain_example(tmp_path, name="cli-iso")
  res_frc = _run_texsys_cli("build", "--target", "frc-branch-isolation-case", "-p", str(proj))
  assert res_frc.returncode == 1, res_frc.stderr + res_frc.stdout
  res_iso = _run_texsys_cli("build", "--target", "trc-branch-isolation-case", "-p", str(proj))
  assert res_iso.returncode == 1, res_iso.stderr + res_iso.stdout
  iso_report = json.loads((proj / "build" / "checks" / "trc-18-to-17-branch-deficit.json").read_text(encoding="utf-8"))
  assert iso_report["checks"]["energy_balance"]["RACK01-120KW-BALANCE"]["residual_kw"] == pytest.approx(3.96)
