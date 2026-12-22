"""Tests for stateless open-topology candidate evaluation, UNSAT core, sensitivity hints, and MCP tool."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

from texsys.formal import _load_json
from cli_process import ProjectMcpRunner as TexsysMcpServer
from texsys_datacenter.cosim import load_official_pdk_liberties
from texsys_datacenter.synthesis import (
  evaluate_candidate,
  evaluate_fast_loop_candidate,
  parse_synthesis_intent,
  run_dual_loop_synthesis,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
INTENT_PATH = REPO_ROOT / "examples/aidc-sysda-synthesis/src/aidc.intent.json"


def _load_sample_intent() -> tuple[dict, object]:
  raw = _load_json(INTENT_PATH.read_text(encoding="utf-8"))
  return raw, parse_synthesis_intent(raw)


def _call_mcp(server: TexsysMcpServer, name: str, arguments: dict) -> dict:
  resp = server.handle_message({
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {"name": name, "arguments": arguments},
  })
  assert resp is not None and "result" in resp, f"Unexpected RPC response: {resp}"
  res = resp["result"]
  return {
    "isError": bool(res.get("isError", False)),
    "data": json.loads(res["content"][0]["text"]),
  }


def test_evaluate_candidate_matches_legacy_7knob_and_runs_dual_loop():
  raw, intent = _load_sample_intent()
  libs = load_official_pdk_liberties(INTENT_PATH.parent.parent)

  knobs = {
    "candidate_id": "LEGACY-CHECK",
    "row_count": 4,
    "aisle_width_m": 1.8,
    "cdu_topology": "end-of-row",
    "tcs_header_dn_mm": 200,
    "buffer_tank_m3": 60.0,
    "fws_supply_c": 22.0,
    "pid_profile": "balanced",
  }
  legacy = evaluate_fast_loop_candidate(
    intent,
    candidate_id="LEGACY-CHECK",
    row_count=4,
    aisle_width_m=1.8,
    cdu_topology="end-of-row",
    tcs_header_dn_mm=200,
    buffer_tank_m3=60.0,
    fws_supply_c=22.0,
    pid_profile="balanced",
    liberties=libs,
  )
  ev = evaluate_candidate(knobs, intent, run_slow_loop=True, liberties=libs)

  assert ev["status"] == "pass"
  assert ev["fast_loop"]["status"] == legacy["status"]
  assert ev["ppa"] == legacy["ppa"]
  assert ev["interconnect"] == legacy["interconnect"]
  assert ev["pex"] == legacy["pex"]
  assert ev["slow_loop"]["executed"] is True
  assert ev["slow_loop"]["status"] == "pass"
  assert ev["unsat_core"]["conflict_count"] == 0
  assert len(ev["top_bottlenecks"]) >= 7
  assert any(h["kind"] == "continuous" for h in ev["sensitivity_hints"])
  assert any(h["kind"] == "discrete" for h in ev["sensitivity_hints"])


def test_open_topology_heterogeneous_groups_2n_and_ring_busway_pass():
  _, intent = _load_sample_intent()
  libs = load_official_pdk_liberties(INTENT_PATH.parent.parent)

  base_spec = {
    "candidate_id": "OPEN-RADIAL-N1",
    "row_count": 4,
    "aisle_width_m": 1.8,
    "cdu_topology": "in-row-distributed",
    "cdu_redundancy": "N+1",
    "power_topology": "radial",
    "tcs_header_dn_mm": 200,
    "buffer_tank_m3": 60.0,
    "fws_supply_c": 22.0,
    "pid_profile": "balanced",
    "rack_groups": [
      {
        "group_id": "gpu-superpod",
        "rack_count": 32,
        "rack_power_kw": 120.0,
        "liquid_cooling_fraction": 0.90,
        "pod_size_racks": 8,
        "links_per_rack_to_spine": 32,
      },
      {
        "group_id": "cpu-storage-hybrid",
        "rack_count": 16,
        "rack_power_kw": 40.0,
        "liquid_cooling_fraction": 0.50,
        "pod_size_racks": 8,
        "links_per_rack_to_spine": 16,
      },
      {
        "group_id": "oob-mgmt-air",
        "rack_count": 4,
        "rack_power_kw": 12.0,
        "cooling_mode": "air",
      },
    ],
  }
  ev_radial = evaluate_candidate(base_spec, intent, run_slow_loop=True, liberties=libs)
  assert ev_radial["status"] == "pass"
  assert ev_radial["params"]["cdu_redundancy"] == "N+1"
  assert ev_radial["params"]["power_topology"] == "radial"
  assert len(ev_radial["params"]["rack_groups"]) == 3

  ring_2n_spec = {
    **base_spec,
    "candidate_id": "OPEN-RING-2N",
    "cdu_redundancy": "2N",
    "power_topology": "ring",
  }
  ev_ring_2n = evaluate_candidate(ring_2n_spec, intent, run_slow_loop=True, liberties=libs)
  assert ev_ring_2n["status"] == "pass"
  assert ev_ring_2n["params"]["cdu_total"] > ev_radial["params"]["cdu_total"]
  assert ev_ring_2n["pex"]["busway_vdrop_pct"] < ev_radial["pex"]["busway_vdrop_pct"]
  assert ev_ring_2n["pex"]["busway_len_m"] > ev_radial["pex"]["busway_len_m"]
  assert ev_ring_2n["ppa"]["capex_musd"] > ev_radial["ppa"]["capex_musd"]

  dist_2nbus_spec = {
    **base_spec,
    "candidate_id": "OPEN-DIST-2NBUS",
    "cdu_redundancy": "distributed",
    "power_topology": "2N-busway",
  }
  ev_dist = evaluate_candidate(dist_2nbus_spec, intent, run_slow_loop=False, liberties=libs)
  assert ev_dist["status"] == "pass"
  assert ev_dist["pex"]["tcs_header_len_m"] < ev_radial["pex"]["tcs_header_len_m"]
  assert ev_dist["pex"]["busway_vdrop_pct"] < ev_ring_2n["pex"]["busway_vdrop_pct"]


def test_slow_loop_failure_returns_precise_unsat_core_and_sensitivity_hints():
  _, intent = _load_sample_intent()
  libs = load_official_pdk_liberties(INTENT_PATH.parent.parent)

  # Fast loop passes, but tiny buffer_tank_m3=6.0 + aggressive PID fails slow-loop outage & hunting!
  fragile_spec = {
    "candidate_id": "SLOW-TRAP",
    "row_count": 4,
    "aisle_width_m": 1.8,
    "cdu_topology": "end-of-row",
    "tcs_header_dn_mm": 200,
    "buffer_tank_m3": 6.0,
    "fws_supply_c": 22.0,
    "pid_profile": "aggressive",
  }
  ev = evaluate_candidate(fragile_spec, intent, run_slow_loop=True, liberties=libs)

  assert ev["fast_loop"]["status"] == "pass"
  assert ev["slow_loop"]["status"] == "fail"
  assert ev["status"] == "fail"
  assert ev["top_bottlenecks"][0]["status"] == "FAIL"
  assert ev["top_bottlenecks"][0]["margin_pct"] < 0.0
  assert ev["unsat_core"]["conflict_count"] >= 1
  assert any(cid.startswith("SLOW-") for cid in ev["unsat_core"]["conflict_ids"])
  assert {"buffer_tank_m3", "pid_profile"} & set(ev["unsat_core"]["coupled_variables"])
  assert len(ev["unsat_core"]["minimal_relaxation_hints"]) >= 1

  hints_by_var = {h["variable"]: h for h in ev["sensitivity_hints"]}
  assert "pid_profile" in hints_by_var
  assert hints_by_var["pid_profile"]["recommended_value"] == "balanced"
  assert hints_by_var["pid_profile"]["delta_worst_margin_pct"] > 0.0

  # Follow gradient Step 1 -> switch pid_profile to balanced; thermal ride-through still fails -> buffer_tank_m3 increase!
  step2 = evaluate_candidate({**fragile_spec, "pid_profile": "balanced"}, intent, run_slow_loop=True, liberties=libs)
  assert step2["status"] == "fail"
  assert "SLOW-UTILITY_OUTAGE_RIDE_THROUGH-TCS-TEMP" in step2["unsat_core"]["conflict_ids"]
  step2_hints = {h["variable"]: h for h in step2["sensitivity_hints"]}
  assert step2_hints["buffer_tank_m3"]["recommended_direction"] == "increase"
  assert step2_hints["buffer_tank_m3"]["worst_margin_sensitivity"] > 0.0

  # Follow gradient Step 2 -> increase buffer_tank_m3 to 60.0 -> full pass!
  step3 = evaluate_candidate({**fragile_spec, "pid_profile": "balanced", "buffer_tank_m3": 60.0}, intent, run_slow_loop=True, liberties=libs)
  assert step3["status"] == "pass"


def test_copper_cliff_and_busway_drc_failure_produces_actionable_unsat_and_gradients():
  raw, _ = _load_sample_intent()
  # Tighter copper reach + tight PUE + tight busway vdrop
  raw["interconnect"]["copper_max_reach_m"] = 2.0
  raw["limits"]["max_pue"] = 1.15
  raw["limits"]["max_busway_vdrop_pct"] = 0.25
  tight_intent = parse_synthesis_intent(raw)
  libs = load_official_pdk_liberties(INTENT_PATH.parent.parent)

  bad_spec = {
    "candidate_id": "CLIFF-DRC-FAIL",
    "row_count": 2,
    "aisle_width_m": 2.2,
    "cdu_topology": "in-row-distributed",
    "power_topology": "radial",
    "tcs_header_dn_mm": 150,
    "buffer_tank_m3": 45.0,
    "fws_supply_c": 18.0,
    "pid_profile": "balanced",
  }
  ev = evaluate_candidate(bad_spec, tight_intent, run_slow_loop=False, liberties=libs)

  assert ev["status"] == "fail"
  assert ev["interconnect"]["optical_links"] > 0
  assert "DRC-PUE" in ev["unsat_core"]["conflict_ids"]
  assert "DRC-BUSWAY-VDROP" in ev["unsat_core"]["conflict_ids"]
  assert any("Copper->optical cliff active" in h for h in ev["unsat_core"]["minimal_relaxation_hints"])

  hints_by_var = {h["variable"]: h for h in ev["sensitivity_hints"]}
  assert hints_by_var["power_topology"]["recommended_value"] in {"ring", "2N-busway"}
  assert hints_by_var["fws_supply_c"]["recommended_direction"] == "increase"


def test_missing_pdk_and_out_of_range_inputs_enforce_four_state_discipline(tmp_path: Path):
  _, intent = _load_sample_intent()
  libs = load_official_pdk_liberties(INTENT_PATH.parent.parent)
  valid_spec = {
    "row_count": 4,
    "aisle_width_m": 1.8,
    "cdu_topology": "end-of-row",
    "tcs_header_dn_mm": 200,
    "buffer_tank_m3": 60.0,
    "fws_supply_c": 22.0,
    "pid_profile": "balanced",
  }

  # 1. Missing PDK tables -> indeterminate (never pass!)
  ev_empty_lib = evaluate_candidate(valid_spec, intent, run_slow_loop=False, liberties={})
  assert ev_empty_lib["status"] == "indeterminate"
  assert "missing-pdk-liberty" in ev_empty_lib["reason"]

  ev_no_repo_pdk = evaluate_candidate(valid_spec, intent, run_slow_loop=False, liberties=None, repo_root=tmp_path)
  assert ev_no_repo_pdk["status"] == "indeterminate"

  # 2. Out-of-calibrated-PDK-range FWS temperature -> indeterminate with recovery hint
  ev_oob_fws = evaluate_candidate(
    {**valid_spec, "fws_supply_c": 45.0},
    intent,
    run_slow_loop=False,
    liberties=libs,
  )
  assert ev_oob_fws["status"] == "indeterminate"
  assert "cdu-liberty" in ev_oob_fws["reason"]
  assert ev_oob_fws["unsat_core"]["conflict_ids"] == ["PDK-INDETERMINATE"]
  assert any(h["variable"] == "fws_supply_c" and h["recommended_direction"] == "decrease" for h in ev_oob_fws["sensitivity_hints"])

  # 3. Malformed / physically invalid / unknown enum inputs -> error
  bad_cases = [
    {},
    {**valid_spec, "row_count": 0},
    {**valid_spec, "row_count": True},
    {**valid_spec, "aisle_width_m": -1.5},
    {**valid_spec, "buffer_tank_m3": -2.0},
    {**valid_spec, "cdu_redundancy": "3N-magic"},
    {**valid_spec, "power_topology": "wireless"},
    {**valid_spec, "liquid_cooling_fraction": 1.25},
    {**valid_spec, "rack_groups": []},
  ]
  for bad in bad_cases:
    ev_err = evaluate_candidate(bad, intent, run_slow_loop=False, liberties=libs)
    assert ev_err["status"] == "error", f"Expected error for {bad!r}, got {ev_err['status']}"


def test_backward_compatible_run_dual_loop_synthesis():
  raw, _ = _load_sample_intent()
  raw["design_space"] = {
    "row_counts": [2, 4],
    "aisle_widths_m": [1.8],
    "cdu_topologies": ["end-of-row"],
    "tcs_header_dn_mm": [200],
    "buffer_tank_volumes_m3": [6.0, 60.0],
    "fws_supply_temps_c": [22.0],
    "pid_profiles": ["balanced"],
  }
  report = run_dual_loop_synthesis(parse_synthesis_intent(raw), repo_root=INTENT_PATH.parent.parent, top_k=4)
  assert report["status"] == "pass"
  assert report["fast_loop"]["evaluated_count"] == 4
  assert report["slow_loop"]["rejected_by_slow_loop_count"] >= 1
  assert report["recommended"] is not None
  assert report["recommended"]["params"]["buffer_tank_m3"] == 60.0


def test_mcp_evaluate_candidate_tool_end_to_end(tmp_path: Path):
  proj = tmp_path / "aidc-ws"
  (proj / "src").mkdir(parents=True)
  shutil.copy2(INTENT_PATH, proj / "src" / "aidc.intent.json")
  from texsys.dependencies import lock_project
  manifest = (INTENT_PATH.parent.parent / "texsys.toml").read_text()
  (proj / "texsys.toml").write_text(manifest.replace("../../packages/", f"{REPO_ROOT}/packages/"))
  lock_project(proj)
  empty_pdk = tmp_path / "empty-pdk"
  empty_pdk.mkdir()

  server = TexsysMcpServer(tmp_path)
  tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
  tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
  assert "texsys_sysda_evaluate_candidate" in tool_names

  # 1. Passing open-topology evaluation reading project src/aidc.intent.json
  ok_res = _call_mcp(
    server,
    "texsys_sysda_evaluate_candidate",
    {
      "path": "aidc-ws",
      "run_slow_loop": False,
      "topology_spec": {
        "candidate_id": "MCP-OPEN-PASS",
        "row_count": 4,
        "aisle_width_m": 1.8,
        "cdu_topology": "in-row-distributed",
        "cdu_redundancy": "2N",
        "power_topology": "ring",
        "tcs_header_dn_mm": 200,
        "buffer_tank_m3": 60.0,
        "fws_supply_c": 22.0,
        "pid_profile": "balanced",
      },
    },
  )
  assert ok_res["isError"] is False
  assert ok_res["data"]["status"] == "pass"
  assert ok_res["data"]["params"]["cdu_redundancy"] == "2N"
  assert ok_res["data"]["params"]["power_topology"] == "ring"
  assert len(ok_res["data"]["sensitivity_hints"]) >= 6

  # 2. Slow-loop failure via MCP returns fail + unsat_core
  fail_res = _call_mcp(
    server,
    "texsys_sysda_evaluate_candidate",
    {
      "path": "aidc-ws",
      "run_slow_loop": True,
      "topology_spec": {
        "row_count": 4,
        "aisle_width_m": 1.8,
        "cdu_topology": "end-of-row",
        "tcs_header_dn_mm": 200,
        "buffer_tank_m3": 6.0,
        "fws_supply_c": 22.0,
        "pid_profile": "aggressive",
      },
    },
  )
  assert fail_res["isError"] is False
  assert fail_res["data"]["status"] == "fail"
  assert fail_res["data"]["unsat_core"]["conflict_count"] >= 1

  # 3. External PDK directory may never replace this project closure.
  indet_res = _call_mcp(
    server,
    "texsys_sysda_evaluate_candidate",
    {
      "path": "aidc-ws",
      "pdk_root": str(empty_pdk),
      "topology_spec": {"row_count": 4, "aisle_width_m": 1.8},
    },
  )
  assert indet_res["isError"] is True

  # 4. Path traversal outside MCP server root must be rejected
  esc_res = _call_mcp(
    server,
    "texsys_sysda_evaluate_candidate",
    {
      "path": "aidc-ws",
      "intent_file": "../../etc/passwd",
      "topology_spec": {"row_count": 4, "aisle_width_m": 1.8},
    },
  )
  assert esc_res["isError"] is True
