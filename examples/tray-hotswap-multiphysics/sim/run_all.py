"""One-command pipeline: Geometry PEX -> 6-Scenario Multiphysics Solve -> USD + CaeOverlay + Sign-off + Interactive Viewer."""

from __future__ import annotations

import json
from pathlib import Path
import time

from .exporters import export_cae_overlay, export_signoff_reports, export_usda_scene
from .multiphysics_solver import run_hotswap_simulation
from .pex_geometry import extract_rack_physics
from .scenarios import SCENARIOS
from .viewer_builder import export_interactive_viewer


def main() -> None:
  t0 = time.time()
  root = Path(__file__).resolve().parent.parent
  geom_path = root / "src" / "rack_geometry.json"
  build_dir = root / "build"

  pex_nominal = extract_rack_physics(geom_path)
  pex_out = build_dir / "pex" / "rack-pex.json"
  pex_out.parent.mkdir(parents=True, exist_ok=True)
  pex_out.write_text(json.dumps(pex_nominal.as_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

  results = []
  scenarios_meta = {}
  for sc in SCENARIOS:
    pex = (
      pex_nominal
      if sc.ops.gas_fraction_override is None
      else extract_rack_physics(geom_path, gas_fraction_override=sc.ops.gas_fraction_override)
    )
    res = run_hotswap_simulation(pex, sc.ops, scenario_id=sc.id, scenario_name=sc.name)
    results.append(res)
    scenarios_meta[sc.id] = {
      "category": sc.category,
      "description": sc.description,
      "expected_status": sc.expected_status,
    }
    export_cae_overlay(pex, res, build_dir / "cae" / f"{sc.id}.cae-overlay.json")

  # Export primary USD scene with timeSamples tray slide-out animation (using S2 slam-pull or S1 nominal)
  usd_path = export_usda_scene(pex_nominal, results[0], build_dir / "scenes" / "rack-hotswap.usda")
  json_rep, md_rep = export_signoff_reports(pex_nominal, results, scenarios_meta, build_dir / "reports")
  viewer_path = export_interactive_viewer(
    pex_nominal, results, scenarios_meta, build_dir / "viewer" / "tray-hotswap-studio.html"
  )

  matched = sum(1 for r in results if r["status"] == scenarios_meta[r["scenario_id"]]["expected_status"])
  print(f"PEX extracted:      {pex_out}")
  print(f"USD scene:          {usd_path}")
  print(f"Sign-off report:    {md_rep}")
  print(f"Interactive viewer: {viewer_path}")
  print(f"Scenarios matched:  {matched}/{len(results)} in {time.time() - t0:.2f}s")
  for r in results:
    c = r["checks"]
    print(
      f"  - {r['scenario_id']:28s} {r['status'].upper():4s} "
      f"Pmax={c['water_hammer_pressure']['value']:5.1f} kPa  "
      f"Pmin={c['min_return_pressure_cavitation']['value']:5.1f} kPa  "
      f"Tj_nb={c['neighbor_gpu_max_tj']['value']:4.1f} C  "
      f"dP_osc={c['cdu_dp_oscillation']['value']:4.1f} kPa"
    )


if __name__ == "__main__":
  main()
