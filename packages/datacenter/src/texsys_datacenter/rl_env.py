"""Headless high-throughput Gym-compatible RL environment for L4 AIDC synthesis."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from pathlib import Path
import random
from typing import Any

from .fault_matrix import run_fault_matrix, validate_outages

REPO_ROOT = Path(__file__).resolve().parents[4]


def _ensure_datacenter_imports() -> tuple[Any, Any, Any, Any]:
  from texsys_datacenter import cosim, pnr, synthesis, valuation_aidc  # noqa: PLC0415

  return synthesis, cosim, pnr, valuation_aidc


ACTION_BOUNDS: dict[str, Any] = {
  "row_count": (1, 12),
  "aisle_width_m": (0.9, 4.5),
  "cdu_topology": ("end-of-row", "in-row-distributed"),
  "tcs_header_dn_mm": (80, 600),
  "buffer_tank_m3": (0.0, 250.0),
  "fws_supply_c": (8.0, 35.0),
  "pid_profile": ("balanced", "aggressive"),
}

_FAST_LOOP_TOTAL_CHECKS = 7  # hall_length, hall_width, floor_load, tcs_dp, busway_vdrop, pue, hx_pinch (+ pnr)


@dataclass(frozen=True)
class ScenarioSpec:
  """Procedural AIDC scenario sampled by split."""

  split: str
  seed: int
  project_name: str
  liquid_rack_count: int
  rack_power_kw: float
  wet_bulb_c: float
  max_pue: float
  copper_max_reach_m: float
  max_length_m: float
  max_width_m: float
  climate_profile: str
  obstacles: tuple[dict[str, Any], ...]


def sample_procedural_scenario(seed: int, split: str) -> ScenarioSpec:
  """Sample a deterministic AIDC scenario from disjoint train vs heldout_test distributions."""
  if split not in {"train", "heldout_test"}:
    raise ValueError(f"Unsupported split {split!r}; expected 'train' or 'heldout_test'.")

  rng = random.Random(f"{split}:{seed}")
  if split == "train":
    liquid_rack_count = rng.choice((16, 20, 24, 28, 32))
    rack_power_kw = round(rng.uniform(90.0, 130.0), 2)
    wet_bulb_c = round(rng.uniform(16.0, 24.5), 2)
    max_pue = round(rng.uniform(1.22, 1.32), 3)
    copper_max_reach_m = round(rng.uniform(4.5, 6.0), 2)
    max_length_m = round(rng.uniform(36.0, 44.0), 2)
    max_width_m = round(rng.uniform(24.0, 30.0), 2)
    climate_profile = "temperate" if wet_bulb_c >= 20.0 else "cold-dry"
    n_obs = rng.choice((1, 2))
    obstacles = tuple(
      {
        "id": f"TRAIN-COL-{i + 1}",
        "kind": "column",
        "origin_m": [round(8.0 + i * 7.5 + rng.uniform(0.0, 1.5), 2), round(rng.uniform(6.0, 12.0), 2), 0.0],
        "size_m": [0.6, 0.6, 4.5],
      }
      for i in range(n_obs)
    )
  else:
    # Held-out test split uses strictly disjoint higher density, hotter wet-bulb, tighter PUE/copper, and larger halls
    liquid_rack_count = rng.choice((36, 40, 48))
    rack_power_kw = round(rng.uniform(135.0, 165.0), 2)
    wet_bulb_c = round(rng.uniform(25.0, 27.8), 2)
    max_pue = round(rng.uniform(1.18, 1.215), 3)
    copper_max_reach_m = round(rng.uniform(3.5, 4.3), 2)
    max_length_m = round(rng.uniform(46.0, 56.0), 2)
    max_width_m = round(rng.uniform(32.0, 40.0), 2)
    climate_profile = "hot-humid"
    n_obs = rng.choice((2, 3))
    obstacles = tuple(
      {
        "id": f"TEST-SHAFT-{i + 1}",
        "kind": "shaft",
        "origin_m": [round(19.0 + i * 5.5 + rng.uniform(0.0, 1.2), 2), round(rng.uniform(14.5, 22.0), 2), 0.0],
        "size_m": [1.2, 1.2, 4.5],
      }
      for i in range(n_obs)
    )

  return ScenarioSpec(
    split=split,
    seed=seed,
    project_name=f"rl-{split}-{seed}",
    liquid_rack_count=liquid_rack_count,
    rack_power_kw=rack_power_kw,
    wet_bulb_c=wet_bulb_c,
    max_pue=max_pue,
    copper_max_reach_m=copper_max_reach_m,
    max_length_m=max_length_m,
    max_width_m=max_width_m,
    climate_profile=climate_profile,
    obstacles=obstacles,
  )


class TexSysGymEnv:
  """Headless Gymnasium-compatible environment backed by TexSys fast/slow solvers & 5D valuation."""

  def __init__(
    self,
    *,
    max_steps: int = 16,
    always_run_slow_loop: bool = False,
    terminate_on_pass: bool = True,
    repo_root: Path | None = None,
    fault_outages_s: Sequence[int] | None = None,
  ) -> None:
    if max_steps < 1:
      raise ValueError("max_steps must be >= 1.")
    self.max_steps = int(max_steps)
    self.always_run_slow_loop = bool(always_run_slow_loop)
    self.terminate_on_pass = bool(terminate_on_pass)
    self.fault_outages_s = None if fault_outages_s is None else validate_outages(fault_outages_s)
    self.repo_root = (repo_root or REPO_ROOT / "examples/aidc-sysda-synthesis").resolve()

    synthesis, cosim, pnr, valuation_aidc = _ensure_datacenter_imports()
    self._synthesis = synthesis
    self._cosim = cosim
    self._pnr = pnr
    self._valuation = valuation_aidc
    self._liberties = cosim.load_official_pdk_liberties(self.repo_root)
    self._scenarios = cosim.default_slow_loop_scenarios()

    self.action_spec = ACTION_BOUNDS
    self.observation_spec = {
      "vector_dim": 11,
      "vector_fields": (
        "liquid_rack_count",
        "rack_power_kw",
        "wet_bulb_c",
        "max_pue",
        "copper_max_reach_m",
        "max_length_m",
        "max_width_m",
        "prev_hard_gate_rate",
        "prev_score_100",
        "prev_unsat_count",
        "step_fraction",
      ),
    }

    self._scenario: ScenarioSpec | None = None
    self._intent: Any = None
    self._pnr_cache: dict[Any, Any] = {}
    self._step_idx = 0
    self._initial_unsat_count = 1
    self._prev_unsat_count = 1
    self._prev_score_100 = 0.0
    self._prev_hard_gate_rate = 0.0
    self._prev_status = "indeterminate"
    self._episode_done = False

  def reset(
    self,
    *,
    seed: int | None = None,
    split: str = "train",
  ) -> tuple[dict[str, Any], dict[str, Any]]:
    """Reset the environment to a procedurally generated scenario from train or heldout_test."""
    actual_seed = 0 if seed is None else int(seed)
    self._scenario = sample_procedural_scenario(actual_seed, split)
    self._pnr_cache = {}
    self._step_idx = 0
    self._episode_done = False
    self._episode_trace_steps = []

    obstacles = self._pnr.parse_obstacles(list(self._scenario.obstacles))
    self._intent = self._synthesis.AidcSynthesisIntent(
      project_name=self._scenario.project_name,
      liquid_rack_count=self._scenario.liquid_rack_count,
      rack_power_kw=self._scenario.rack_power_kw,
      liquid_cooling_fraction=0.90,
      max_length_m=self._scenario.max_length_m,
      max_width_m=self._scenario.max_width_m,
      wet_bulb_c=self._scenario.wet_bulb_c,
      copper_max_reach_m=self._scenario.copper_max_reach_m,
      max_pue=self._scenario.max_pue,
      cdu_rated_kw=1350.0,
      chiller_unit_kw=1800.0,
      obstacles=obstacles,
    )

    # Evaluate an initial unoptimized baseline candidate to establish baseline UNSAT count
    base_eval = self._evaluate_params(
      {
        "row_count": 2,
        "aisle_width_m": 1.4,
        "cdu_topology": "end-of-row",
        "tcs_header_dn_mm": 150,
        "buffer_tank_m3": 6.0,
        "fws_supply_c": 24.0,
        "pid_profile": "balanced",
      },
      run_slow=True,
    )
    self._initial_unsat_count = max(1, int(base_eval["unsat_count"]))
    self._prev_unsat_count = int(base_eval["unsat_count"])
    self._prev_score_100 = float(base_eval["valuation_score_100"])
    self._prev_hard_gate_rate = float(base_eval["hard_gate_pass_rate"])
    self._prev_status = str(base_eval["status"])

    obs = self._build_observation()
    info = {
      "split": split,
      "seed": actual_seed,
      "scenario": {
        "project_name": self._scenario.project_name,
        "liquid_rack_count": self._scenario.liquid_rack_count,
        "rack_power_kw": self._scenario.rack_power_kw,
        "wet_bulb_c": self._scenario.wet_bulb_c,
        "max_pue": self._scenario.max_pue,
        "copper_max_reach_m": self._scenario.copper_max_reach_m,
        "max_length_m": self._scenario.max_length_m,
        "max_width_m": self._scenario.max_width_m,
        "climate_profile": self._scenario.climate_profile,
        "obstacle_count": len(self._scenario.obstacles),
      },
      "baseline_status": self._prev_status,
      "baseline_unsat_count": self._prev_unsat_count,
      "baseline_score_100": self._prev_score_100,
    }
    if "fault_matrix" in base_eval:
      info["baseline_fault_matrix"] = base_eval["fault_matrix"]
    if "reason" in base_eval:
      info["baseline_reason"] = base_eval["reason"]
    return obs, info

  def _build_observation(self) -> dict[str, Any]:
    assert self._scenario is not None
    sc = self._scenario
    vec = [
      float(sc.liquid_rack_count),
      float(sc.rack_power_kw),
      float(sc.wet_bulb_c),
      float(sc.max_pue),
      float(sc.copper_max_reach_m),
      float(sc.max_length_m),
      float(sc.max_width_m),
      float(self._prev_hard_gate_rate),
      float(self._prev_score_100 / 100.0),
      float(self._prev_unsat_count),
      float(self._step_idx / max(1, self.max_steps)),
    ]
    return {
      "vector": vec,
      "split": sc.split,
      "step_idx": self._step_idx,
      "prev_status": self._prev_status,
      "prev_score_100": round(self._prev_score_100, 4),
      "prev_hard_gate_rate": round(self._prev_hard_gate_rate, 4),
      "prev_unsat_count": self._prev_unsat_count,
      "intent": {
        "liquid_rack_count": sc.liquid_rack_count,
        "rack_power_kw": sc.rack_power_kw,
        "wet_bulb_c": sc.wet_bulb_c,
        "max_pue": sc.max_pue,
        "copper_max_reach_m": sc.copper_max_reach_m,
        "max_length_m": sc.max_length_m,
        "max_width_m": sc.max_width_m,
        "obstacle_count": len(sc.obstacles),
      },
    }

  def _parse_and_validate_action(
    self,
    action: Mapping[str, Any] | Sequence[Any],
  ) -> tuple[dict[str, Any] | None, str | None, str | None]:
    """Validate action strictly; never clamp invalid values."""
    if isinstance(action, Mapping):
      required = (
        "row_count",
        "aisle_width_m",
        "cdu_topology",
        "tcs_header_dn_mm",
        "buffer_tank_m3",
        "fws_supply_c",
        "pid_profile",
      )
      missing = [k for k in required if k not in action]
      if missing:
        return None, "error", f"ACTION-MISSING-KEYS: {', '.join(missing)}"
      raw = dict(action)
    elif isinstance(action, Sequence) and not isinstance(action, (str, bytes, bytearray)):
      if len(action) != 7:
        return None, "error", f"ACTION-INVALID-LENGTH: expected 7 elements, got {len(action)}"
      topo_opts = ACTION_BOUNDS["cdu_topology"]
      pid_opts = ACTION_BOUNDS["pid_profile"]
      raw_topo = action[2]
      raw_pid = action[6]
      if isinstance(raw_topo, (int, float)) and not isinstance(raw_topo, bool) and math.isfinite(float(raw_topo)):
        idx_t = int(round(float(raw_topo)))
        if idx_t not in (0, 1):
          return None, "indeterminate", f"ACTION-OUT-OF-RANGE: cdu_topology index {raw_topo}"
        raw_topo = topo_opts[idx_t]
      if isinstance(raw_pid, (int, float)) and not isinstance(raw_pid, bool) and math.isfinite(float(raw_pid)):
        idx_p = int(round(float(raw_pid)))
        if idx_p not in (0, 1):
          return None, "indeterminate", f"ACTION-OUT-OF-RANGE: pid_profile index {raw_pid}"
        raw_pid = pid_opts[idx_p]
      raw = {
        "row_count": action[0],
        "aisle_width_m": action[1],
        "cdu_topology": raw_topo,
        "tcs_header_dn_mm": action[3],
        "buffer_tank_m3": action[4],
        "fws_supply_c": action[5],
        "pid_profile": raw_pid,
      }
    else:
      return None, "error", f"ACTION-INVALID-TYPE: expected Mapping or 7-tuple, got {type(action).__name__}"

    numeric_fields = ("row_count", "aisle_width_m", "tcs_header_dn_mm", "buffer_tank_m3", "fws_supply_c")
    for field_name in numeric_fields:
      val = raw[field_name]
      if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        return None, "error", f"ACTION-NON-FINITE: {field_name}={val!r}"

    row_count = int(round(float(raw["row_count"])))
    aisle_width_m = float(raw["aisle_width_m"])
    tcs_header_dn_mm = int(round(float(raw["tcs_header_dn_mm"])))
    buffer_tank_m3 = float(raw["buffer_tank_m3"])
    fws_supply_c = float(raw["fws_supply_c"])
    cdu_topology = raw["cdu_topology"]
    pid_profile = raw["pid_profile"]

    if cdu_topology not in ACTION_BOUNDS["cdu_topology"]:
      return None, "indeterminate", f"ACTION-OUT-OF-RANGE: cdu_topology={cdu_topology!r}"
    if pid_profile not in ACTION_BOUNDS["pid_profile"]:
      return None, "indeterminate", f"ACTION-OUT-OF-RANGE: pid_profile={pid_profile!r}"

    for fname, fval in (
      ("row_count", row_count),
      ("aisle_width_m", aisle_width_m),
      ("tcs_header_dn_mm", tcs_header_dn_mm),
      ("buffer_tank_m3", buffer_tank_m3),
      ("fws_supply_c", fws_supply_c),
    ):
      lo, hi = ACTION_BOUNDS[fname]
      if fval < lo or fval > hi:
        return None, "indeterminate", f"ACTION-OUT-OF-RANGE: {fname}={fval} outside [{lo}, {hi}]"

    return (
      {
        "row_count": row_count,
        "aisle_width_m": round(aisle_width_m, 4),
        "cdu_topology": str(cdu_topology),
        "tcs_header_dn_mm": tcs_header_dn_mm,
        "buffer_tank_m3": round(buffer_tank_m3, 4),
        "fws_supply_c": round(fws_supply_c, 4),
        "pid_profile": str(pid_profile),
      },
      None,
      None,
    )

  def _evaluate_params(self, params: dict[str, Any], *, run_slow: bool) -> dict[str, Any]:
    assert self._scenario is not None and self._intent is not None
    cand = self._synthesis.evaluate_fast_loop_candidate(
      self._intent,
      candidate_id=f"STEP-{self._step_idx:03d}",
      row_count=int(params["row_count"]),
      aisle_width_m=float(params["aisle_width_m"]),
      cdu_topology=str(params["cdu_topology"]),
      tcs_header_dn_mm=int(params["tcs_header_dn_mm"]),
      buffer_tank_m3=float(params["buffer_tank_m3"]),
      fws_supply_c=float(params["fws_supply_c"]),
      pid_profile=str(params["pid_profile"]),
      liberties=self._liberties,
      pnr_cache=self._pnr_cache,
    )
    # A Liberty lookup can be outside the table even for a valid Gym action.
    # There is no plant to simulate or value in that case.
    if cand["status"] in {"indeterminate", "error"}:
      reason = cand.get("reason") or "fast-loop-unavailable"
      return {
        "status": cand["status"],
        "reason": reason,
        "hard_gate": False,
        "hard_gate_pass_rate": 0.0,
        "valuation_score_100": 0.0,
        "diagnostic_score_100": 0.0,
        "unsat_count": 0,
        "fast_violations": [],
        "slow_failures": [],
        "params": dict(params),
      }
    fast_violations = list(cand.get("drc_violations") or [])
    fast_passed = cand["status"] == "pass"

    slow_matrix: dict[str, Any] | None = None
    slow_failures: list[str] = []
    if fast_passed or run_slow or self.fault_outages_s is not None:
      plant = self._synthesis.candidate_to_plant_config(self._intent, cand, self._liberties)
      if self.fault_outages_s is None:
        slow_matrix = self._cosim.run_slow_loop_matrix(plant, scenarios=self._scenarios)
      else:
        slow_matrix = run_fault_matrix(plant, self.fault_outages_s)
      slow_failures = [
        f"{sc['scenario']}: {'; '.join(sc.get('failures') or ([sc['reason']] if sc.get('reason') else [sc['status']]))}"
        for sc in slow_matrix["scenarios"]
        if sc["status"] != "pass"
      ]

    total_slow = slow_matrix["total_count"] if slow_matrix is not None else len(self._scenarios)
    slow_passed_cnt = int(slow_matrix["passed_count"]) if slow_matrix is not None else 0
    fast_pass_frac = max(0.0, (_FAST_LOOP_TOTAL_CHECKS - len(fast_violations)) / float(_FAST_LOOP_TOTAL_CHECKS))
    if slow_matrix is not None:
      slow_pass_frac = slow_passed_cnt / float(max(1, total_slow))
      hard_gate_pass_rate = 0.5 * fast_pass_frac + 0.5 * slow_pass_frac
    else:
      hard_gate_pass_rate = 0.5 * fast_pass_frac

    slow_status = str(slow_matrix["status"]) if slow_matrix is not None else "fail"
    if cand["status"] == "indeterminate" or slow_status == "indeterminate":
      overall_status = "indeterminate"
    elif cand["status"] == "error" or slow_status == "error":
      overall_status = "error"
    elif fast_passed and slow_status == "pass":
      overall_status = "pass"
    else:
      overall_status = "fail"

    hard_gate = overall_status == "pass"
    pex = cand["pex"]
    geom = cand["geometry"]
    ic = cand["interconnect"]
    val_input = {
      "it_power_kw": self._intent.total_it_kw,
      "liquid_cooling_fraction": self._intent.liquid_cooling_fraction,
      "total_racks": self._intent.liquid_rack_count + self._intent.air_rack_count,
      "liquid_racks": self._intent.liquid_rack_count,
      "air_racks": self._intent.air_rack_count,
      "tcs_supply_c": self._intent.tcs_supply_setpoint_c,
      "fws_supply_c": float(params["fws_supply_c"]),
      "tcs_dp_kpa": float(pex["tcs_total_dp_kpa"]),
      "busway_vdrop_pct": float(pex["busway_vdrop_pct"]),
      "floor_load_kpa": float(geom["floor_load_kpa"]),
      "copper_links": int(ic["copper_links"]),
      "aoc_links": 0,
      "optical_links": int(ic["optical_links"]),
      "power_redundancy": "2N",
      "cdu_redundancy": "N+1",
      "prefabrication_ratio": 0.70,
      "second_source_coverage": 0.85,
    }
    violations_structured = [
      {"rule": v.split(":", 1)[0], "domain": "SYSDA", "target": v, "message": v}
      for v in (fast_violations + slow_failures)
    ]
    val_res = self._valuation.evaluate_aidc_5d_valuation(
      val_input,
      hard_gate=hard_gate,
      violations=violations_structured,
      climate_profile=self._scenario.climate_profile,
    )
    diag_score = float(val_res.get("diagnostic_score_100", 0.0))
    unsat_count = len(fast_violations) + len(slow_failures)
    return {
      "status": overall_status,
      "hard_gate": hard_gate,
      "hard_gate_pass_rate": round(hard_gate_pass_rate, 6),
      "valuation_score_100": float(val_res.get("total_score_100", 0.0)) if hard_gate else diag_score,
      "diagnostic_score_100": diag_score,
      "unsat_count": unsat_count,
      "fast_violations": fast_violations,
      "slow_failures": slow_failures,
      "ppa": cand["ppa"],
      "interconnect": ic,
      "pex": pex,
      "params": cand["params"],
      **({"fault_matrix": slow_matrix} if self.fault_outages_s is not None else {}),
    }

  def step(
    self,
    action: Mapping[str, Any] | Sequence[Any],
  ) -> tuple[dict[str, Any], float, bool, bool, dict[str, Any]]:
    """Advance environment one step using candidate topology/control action."""
    if self._scenario is None or self._intent is None:
      raise RuntimeError("Call reset() before step().")

    self._step_idx += 1
    parsed, err_status, err_msg = self._parse_and_validate_action(action)
    if parsed is None:
      assert err_status in {"error", "indeterminate"}
      reward = -2.0 if err_status == "error" else -1.5
      self._prev_status = err_status
      self._episode_done = True
      obs = self._build_observation()
      info = {
        "status": err_status,
        "error": err_msg,
        "hard_gate": False,
        "hard_gate_pass_rate": 0.0,
        "valuation_score_100": 0.0,
        "unsat_count": self._prev_unsat_count,
        "unsat_reduction": 0,
        "step_idx": self._step_idx,
        "split": self._scenario.split,
      }
      return obs, reward, True, False, info

    res = self._evaluate_params(parsed, run_slow=self.always_run_slow_loop)
    unsat_count = int(res["unsat_count"])
    unsat_reduction = self._prev_unsat_count - unsat_count
    status = str(res["status"])

    if status == "error":
      reward = -2.0
    elif status == "indeterminate":
      reward = -1.5
    else:
      norm_score = max(0.0, min(1.0, float(res["diagnostic_score_100"]) / 100.0))
      norm_unsat_delta = max(-1.0, min(1.0, unsat_reduction / float(max(1, self._initial_unsat_count))))
      pass_bonus = 0.25 if status == "pass" else 0.0
      reward = round(
        0.45 * float(res["hard_gate_pass_rate"]) + 0.35 * norm_score + 0.10 * norm_unsat_delta + pass_bonus,
        6,
      )

    self._prev_unsat_count = unsat_count
    self._prev_score_100 = float(res["valuation_score_100"])
    self._prev_hard_gate_rate = float(res["hard_gate_pass_rate"])
    self._prev_status = status

    if not hasattr(self, "_episode_trace_steps"):
      self._episode_trace_steps: list[dict[str, Any]] = []
    self._episode_trace_steps.append({
      "step_idx": self._step_idx, "params": dict(parsed), "status": status,
      "unsat_count": unsat_count,
      "unsat_rules": [*res["fast_violations"], *res["slow_failures"]],
      "reason": res.get("reason"),
      "valuation_score_100": float(res["valuation_score_100"]),
      "hard_gate_pass_rate": float(res["hard_gate_pass_rate"]),
      "reward": reward,
      **({"fault_matrix": {
        key: res["fault_matrix"][key] for key in ("input_digest", "digest", "worst_margins")
      }} if "fault_matrix" in res else {}),
    })

    terminated = (status in {"error", "indeterminate"}) or (self.terminate_on_pass and status == "pass")
    truncated = (not terminated) and (self._step_idx >= self.max_steps)
    self._episode_done = terminated or truncated

    obs = self._build_observation()
    info = {**res, "unsat_reduction": unsat_reduction, "step_idx": self._step_idx, "split": self._scenario.split}
    return obs, reward, terminated, truncated, info

  def export_pyramid_trace(self) -> dict[str, Any]:
    """PB-10: Export recorded RL rollout steps as a validated PyramidSpaceTrace v1 payload."""
    from texsys.evidence import canonical_digest  # noqa: PLC0415

    steps = list(getattr(self, "_episode_trace_steps", []))
    proj = self._scenario.project_name if self._scenario else "rl-episode"
    candidates, evaluations, prev_cid = [], {}, None
    for st in steps:
      cid = f"step_{st['step_idx']:02d}"
      matrix = st.get("fault_matrix")
      digest = canonical_digest({
        "project": proj, "step": st["step_idx"], "params": st["params"],
        **({"fault_input_digest": matrix["input_digest"]} if matrix else {}),
      })
      passed = st["status"] == "pass"
      candidates.append({
        "candidate_id": cid, "step_idx": st["step_idx"], "parent_candidate_id": prev_cid,
        "input_digest": digest, "params": st["params"], "all_scenarios_pass": passed, "pareto_optimal": passed,
        "edit_diff": {"summary": f"RL action step {st['step_idx']}"},
      })
      evaluations[cid] = {
        "S0_rl_eval": {
          "status": st["status"], "raw_tier_status": st["status"], "input_digest": digest,
          "solver_evidence": {
            "valuation_score_100": st["valuation_score_100"], "reward": st["reward"],
            **({"fault_digest": matrix["digest"], "worst_margins": matrix["worst_margins"]} if matrix else {}),
          },
          "diagnostics": [
            {"code": r, "severity": "error", "target": cid} for r in [*st["unsat_rules"], st["reason"]] if r
          ],
          "frames": [], "unsat_core": [{"rule": r} for r in st["unsat_rules"] if r], "sensitivity_hints": [],
        }
      }
      prev_cid = cid
    return {
      "schema_version": 1, "kind": "texsys.pyramid_space_trace", "project_name": proj,
      "source_digest": canonical_digest({
        "project": proj, "steps": len(steps), "outages_s": self.fault_outages_s,
        "input_digests": [c["input_digest"] for c in candidates],
      }),
      "scenarios": [{"scenario_id": "S0_rl_eval", "title": "TexSysGymEnv Dual-Loop Evaluation"}],
      "candidates": candidates, "evaluations": evaluations,
      "pareto_frontier": [c["candidate_id"] for c in candidates if c["pareto_optimal"]],
    }



def get_rl_env_provider() -> Any:
  from texsys.providers import make_provider_namespace

  return make_provider_namespace(
    ACTION_BOUNDS=ACTION_BOUNDS,
    ScenarioSpec=ScenarioSpec,
    TexSysGymEnv=TexSysGymEnv,
    sample_procedural_scenario=sample_procedural_scenario,
  )
