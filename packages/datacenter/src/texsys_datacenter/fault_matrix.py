"""Opt-in, inventory-derived fault studies using the AIDC reference co-simulator."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, replace
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, file_digest
from texsys_controls import pid

from . import cosim
from .cosim import AidcPlantConfig, DynamicScenario

DEFAULT_OUTAGES_S = (10, 30, 60, 120, 300)


def validate_outages(durations: Sequence[int]) -> tuple[int, ...]:
  """The reference solver samples electrical transitions on a one-second grid."""
  values = tuple(durations)
  if any(type(t) is not int or not 1 <= t <= 3600 for t in values):
    raise ValueError("Outage durations must be whole seconds in [1, 3600].")
  if len(values) < 2 or len(values) != len(set(values)):
    raise ValueError("Specify at least two distinct outage durations without duplicates.")
  return values


def derive_fault_scenarios(
  plant: AidcPlantConfig,
  outage_durations_s: Sequence[int] = DEFAULT_OUTAGES_S,
) -> tuple[DynamicScenario, ...]:
  """Vary one disturbance at a time, keeping the reference GPU step and observation windows."""
  durations = validate_outages(outage_durations_s)
  ids = [c.cdu_id for c in plant.cdus]
  if not ids or any(not isinstance(i, str) or not i.strip() or i != i.strip() for i in ids):
    raise ValueError("Missing or invalid CDU identity in the plant inventory.")
  if len(set(ids)) != len(ids):
    raise ValueError("Duplicate CDU identity in the plant inventory.")

  step, outage, trip = cosim.default_slow_loop_scenarios()
  cases = [step]
  for seconds in durations:
    extra_s = seconds - outage.outage_duration_s
    cases.append(replace(
      outage,
      name=f"utility_outage_{seconds}s",
      description=f"市电中断 {seconds} s，随后依次并机、冷机重启与爬坡。",
      outage_duration_s=float(seconds),
      duration_s=outage.duration_s + extra_s,
      analysis_start_s=outage.analysis_start_s + extra_s,
    ))
  for cid in ids:
    cases.append(replace(
      trip,
      name=f"single_cdu_trip_{cid}",
      description=f"设计液冷负载的 {trip.initial_load_fraction:.0%} 下，{cid} 于 {trip.cdu_trip_at_s:g} s 退出。",
      cdu_trip_id=cid,
    ))
  return tuple(cases)


def _plant_snapshot(plant: AidcPlantConfig) -> dict[str, Any]:
  # LibertyTable is not a dataclass. Bind the exact PDK content and provenance explicitly.
  snapshot = asdict(replace(plant, cdu_liberty=None, chiller_liberty=None))
  for role, table in (("cdu", plant.cdu_liberty), ("chiller", plant.chiller_liberty)):
    if table is not None:
      snapshot[f"{role}_liberty"] = {
        "model": table.model, "digest": table.digest, "source": table.source,
        "state": table.state, "uncertainty_pct": table.uncertainty_pct,
        "operating_envelope": table.operating_envelope, "limitations": table.limitations,
        "axes": {axis.name: [axis.minimum, axis.maximum] for axis in table.axes},
      }
  for cdu in snapshot["cdus"]:
    if path := cdu["fmu_path"]:
      cdu["fmu_path"] = {"name": path.name, "digest": file_digest(path)}
  return snapshot


def _check_plant(plant: AidcPlantConfig) -> str | None:
  if plant.cdu_liberty is None or plant.chiller_liberty is None:
    return "missing-cdu-or-chiller-liberty"
  for field in (
    "max_rack_c", "max_tcs_supply_c", "wet_bulb_c", "tcs_supply_setpoint_c", "fws_supply_setpoint_c",
    "pex_tcs_holdup_volume_m3", "pex_fws_holdup_volume_m3", "buffer_tank_volume_m3", "chiller_count",
  ):
    if type(getattr(plant, field)) not in (int, float):
      return f"missing-or-invalid-plant-field:{field}"
  if plant.chiller_count < 1 or plant.chiller_count != plant.chiller_staging.total_units:
    return "inconsistent-chiller-inventory"
  positive = [
    plant.design_it_liquid_kw, plant.rack_thermal_capacity_kj_k, plant.chiller_unit_kw,
    plant.tcs_base_volume_m3, plant.buffer_tank_volume_m3 + plant.pex_fws_holdup_volume_m3,
  ]
  for cdu in plant.cdus:
    positive.extend((cdu.rated_kw, cdu.rated_flow_kg_s, cdu.shutoff_head_kpa, cdu.internal_resistance_kpa_per_kg2_s2))
  if any(type(x) not in (float, int) or not math.isfinite(x) or x <= 0 for x in positive):
    return "invalid-capacity-flow-or-volume"
  if min(plant.pex_tcs_holdup_volume_m3, plant.pex_fws_holdup_volume_m3, plant.buffer_tank_volume_m3) < 0:
    return "negative-holdup-or-buffer-volume"
  return None


def run_fault_matrix(
  plant: AidcPlantConfig,
  outage_durations_s: Sequence[int] = DEFAULT_OUTAGES_S,
) -> dict[str, Any]:
  """Run independent scenarios. Never report a complete worst case from partial data."""
  cases = derive_fault_scenarios(plant, outage_durations_s)
  model = {
    "kind": "texsys.aidc.fault-matrix",
    "schema_version": 1,
    "curve_policy": "strict" if plant.chiller_curve_inputs is not None else "clamped-reference",
    "solver_digests": {
      path.name: file_digest(path)
      for path in (Path(__file__), Path(cosim.__file__), Path(pid.__file__))
    },
  }
  snapshot = _plant_snapshot(plant)
  plant_digest = canonical_digest({"model": model, "plant": snapshot})
  invalid = _check_plant(plant)
  results = []
  for case in cases:
    spec = asdict(case)
    input_digest = canonical_digest({"plant_digest": plant_digest, "scenario": spec})
    if invalid:
      result = {"scenario": case.name, "status": "indeterminate", "reason": invalid}
    else:
      try:
        result = cosim.run_aidc_cosim_scenario(plant, case)
      except (ArithmeticError, OSError, RuntimeError, ValueError) as exc:
        result = {"scenario": case.name, "status": "error", "reason": f"{type(exc).__name__}: {exc}"}
    results.append({**result, "spec": spec, "input_digest": input_digest})

  statuses = {item["status"] for item in results}
  status = next(s for s in ("error", "indeterminate", "fail", "pass") if s in statuses)
  worst = {}
  for key in ("rack_margin_k", "tcs_margin_k"):
    if statuses <= {"pass", "fail"} and all(key in r.get("thermal_limits", {}) for r in results):
      limiting = min(results, key=lambda r: r["thermal_limits"][key])
      worst[key] = {"scenario": limiting["scenario"], "value": limiting["thermal_limits"][key]}
    else:
      worst[key] = None

  report = {
    **model,
    "plant": snapshot,
    "plant_digest": plant_digest,
    "input_digest": canonical_digest([r["input_digest"] for r in results]),
    "status": status,
    "passed_count": sum(r["status"] == "pass" for r in results),
    "total_count": len(results),
    "worst_margins": worst,
    "scenarios": results,
  }
  report["digest"] = canonical_digest(report)
  return report
