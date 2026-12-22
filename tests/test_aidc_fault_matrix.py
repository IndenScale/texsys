"""Reference fault studies keep the historical three-case matrix opt-in compatible."""

from dataclasses import replace
from pathlib import Path

import pytest

from texsys_datacenter import cosim
from texsys_datacenter.fault_matrix import DEFAULT_OUTAGES_S, derive_fault_scenarios, run_fault_matrix
from texsys_datacenter.rl_env import TexSysGymEnv

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def plant():
  libs = cosim.load_official_pdk_liberties(ROOT / "examples/aidc-sysda-synthesis")
  return cosim.AidcPlantConfig(
    name="nonconsecutive-cdu-ids",
    design_it_liquid_kw=1500.0,
    fws_supply_setpoint_c=18.0,
    buffer_tank_volume_m3=55.0,
    chiller_unit_kw=1200.0,
    cdus=tuple(cosim.CduGreyBoxSpec(cid) for cid in ("WEST-4", "NORTH-9", "CDU-37")),
    chiller_liberty=libs["chiller"],
    cdu_liberty=libs["cdu"],
  )


def test_inventory_drives_trips_and_actual_recovery(plant):
  matrix = run_fault_matrix(plant, (10, 300))
  assert matrix["passed_count"] == matrix["total_count"] == 6
  trips = {r["spec"]["cdu_trip_id"]: r for r in matrix["scenarios"] if r["spec"]["cdu_trip_id"]}
  assert list(trips) == ["WEST-4", "NORTH-9", "CDU-37"]
  for cid, item in trips.items():
    trace = item["trajectories"]
    trip = trace["times_s"].index(item["spec"]["cdu_trip_at_s"])
    flow = trace["cdu_flow_kg_s"][cid]
    assert flow[trip - 1] > 0 and not any(flow[trip:])
  for item in matrix["scenarios"]:
    assert item["energy_conservation"]["relative_error_pct"] < 0.05
    spec = item["spec"]
    if spec["outage_start_s"] is not None:
      recovered = item["electrical_transitions"][-1]
      assert recovered["state"] == "genset-recovered"
      assert recovered["at_s"] == 20 + spec["outage_duration_s"] + 20 + 120 + 120
      assert spec["duration_s"] - recovered["at_s"] >= spec["tail_window_s"]
  for key, limiting in matrix["worst_margins"].items():
    assert limiting["value"] == min(r["thermal_limits"][key] for r in matrix["scenarios"])
  # The legacy matrix must not be mutated by a plant with different CDU identities.
  legacy = cosim.default_slow_loop_scenarios()
  assert [s.name for s in legacy] == ["gpu_step_load", "utility_outage_ride_through", "single_cdu_trip_and_hunting"]
  assert legacy[1].outage_duration_s == 10 and legacy[2].cdu_trip_id == "CDU-1"


@pytest.mark.parametrize("durations", [(), (10,), (10, 10), (0, 10), (True, 10), (1.2, 10), (10, 3601)])
def test_invalid_durations_cannot_be_rounded_or_skipped(plant, durations):
  with pytest.raises(ValueError, match="duration"):
    derive_fault_scenarios(plant, durations)


def test_invalid_inventory_and_unknown_margins(plant):
  for ids in ((), ("",), ("A", "A")):
    with pytest.raises(ValueError, match="CDU"):
      derive_fault_scenarios(replace(plant, cdus=tuple(cosim.CduGreyBoxSpec(cid) for cid in ids)))
  for invalid in (
    replace(plant, cdu_liberty=None),
    replace(plant, wet_bulb_c=48.0),
    replace(plant, buffer_tank_volume_m3=0),
  ):
    matrix = run_fault_matrix(invalid, (10, 60))
    assert matrix["status"] == "indeterminate"
    assert matrix["passed_count"] == 0
    assert all(r["reason"] for r in matrix["scenarios"])
    assert matrix["worst_margins"] == {"rack_margin_k": None, "tcs_margin_k": None}


def test_gym_counterexample_changes_only_buffer_and_replays():
  def run(volume, durations=DEFAULT_OUTAGES_S):
    env = TexSysGymEnv(max_steps=1, fault_outages_s=durations)
    _, baseline = env.reset(seed=42, split="train")
    _, reward, _, _, info = env.step([4, 1.8, 0, 150, volume, 18, 0])
    matrix = info["fault_matrix"]
    assert matrix["total_count"] == 1 + len(durations) + info["params"]["cdu_total"]
    assert baseline["baseline_fault_matrix"]["status"] == "fail"
    assert info["fast_violations"] == []
    return matrix, reward, env.export_pyramid_trace()["source_digest"]

  good = run(10)
  bad = run(1)
  assert good == run(10)
  assert good[0]["status"] == "pass" and bad[0]["status"] == "fail"
  assert good[0]["input_digest"] != bad[0]["input_digest"] and good[2] != bad[2]
  assert good[1] > bad[1]
  assert bad[0]["passed_count"] == bad[0]["total_count"] - 1
  limiting = bad[0]["worst_margins"]["tcs_margin_k"]
  assert limiting["scenario"] == "utility_outage_300s" and limiting["value"] < 0
  assert all(r["status"] == "pass" for r in bad[0]["scenarios"] if r["scenario"] != limiting["scenario"])


@pytest.mark.parametrize("outages", [None, (10, 60)])
def test_gym_preserves_liberty_domain_failure_in_trace(outages):
  env = TexSysGymEnv(max_steps=1, fault_outages_s=outages, always_run_slow_loop=True)

  def run(temperature):
    env.reset(seed=7, split="train")
    _, reward, done, _, info = env.step([4, 1.8, 0, 250, 55, temperature, 0])
    trace = env.export_pyramid_trace()
    return info, reward, done, trace

  invalid, reward, done, before = run(17.0)
  assert invalid["status"] == "indeterminate" and not invalid["hard_gate"]
  assert invalid["reason"].startswith("cdu-liberty:") and "fault_matrix" not in invalid
  assert reward == -1.5 and done
  evaluation = before["evaluations"]["step_01"]["S0_rl_eval"]
  assert evaluation["diagnostics"][0]["code"] == invalid["reason"] and not evaluation["unsat_core"]
  valid, _, _, after = run(18.0)
  assert valid["status"] == "pass" and valid["hard_gate"]
  assert before["source_digest"] != after["source_digest"]
  assert run(17.0)[3] == before
