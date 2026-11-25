"""Exporters for OpenUSD (.usda with timeSamples), Tex Studio CaeOverlay JSON, and Sign-off Reports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .pex_geometry import ExtractedRackPhysics


def export_usda_scene(
  pex: ExtractedRackPhysics,
  sim_result: dict[str, Any],
  out_path: Path,
) -> Path:
  """Export an OpenUSD ASCII (.usda) scene of the GB300 NVL72 rack with 18 trays,
  22-segment vertical supply/return manifolds, and time-sampled slide-out animation."""
  raw = pex.raw
  rack = raw["rack"]
  tray_spec = rack["tray"]
  man = rack["manifold"]
  frames = sim_result["frames"]
  # Subsample to <= 120 keyframes for compact USD timeSamples
  step = max(1, len(frames) // 120)
  kf = frames[::step]
  if kf[-1]["t_s"] != frames[-1]["t_s"]:
    kf = [*kf, frames[-1]]

  rw, rd, rh = rack["width_m"], rack["depth_m"], rack["height_m"]
  tw, td, th = tray_spec["width_m"], tray_spec["depth_m"], tray_spec["height_m"]
  man_r = man["inner_diameter_m"] * 0.5 + man["wall_thickness_m"]
  n_nodes = pex.manifold_nodes
  dz = pex.manifold_dz_m
  z_bot = man["bottom_z_m"]

  lines = [
    "#usda 1.0",
    "(",
    '    defaultPrim = "RackHotSwap"',
    f'    doc = "TexSys Compute Tray Hot-Swap Multiphysics Scene ({sim_result["scenario_id"]})"',
    "    metersPerUnit = 1.0",
    '    upAxis = "Z"',
    "    startTimeCode = 0",
    f"    endTimeCode = {len(kf) - 1}",
    "    timeCodesPerSecond = 24",
    ")",
    "",
    'def Xform "RackHotSwap" (',
    '    customData = {',
    f'        string scenario = "{sim_result["scenario_id"]}"',
    f'        string status = "{sim_result["status"]}"',
    f'        double waveSpeedMs = {sim_result["wave_speed_m_s"]}',
    "    }",
    ")",
    "{",
    '    def Cube "CabinetFrame"',
    "    {",
    "        double size = 1.0",
    f"        double3 xformOp:translate = ({rw * 0.5:.4f}, {rd * 0.5:.4f}, {rh * 0.5:.4f})",
    f"        float3 xformOp:scale = ({rw:.4f}, {rd:.4f}, {rh:.4f})",
    '        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
    "        color3f[] primvars:displayColor = [(0.16, 0.19, 0.24)]",
    "    }",
    "",
    '    def Scope "ComputeTrays"',
    "    {",
  ]

  base_y = td * 0.5 + 0.04
  for t in pex.trays:
    idx0 = t.index - 1
    # Check if this tray moves in this scenario
    slides = [f["tray_slide_m"][idx0] for f in kf]
    moves = max(slides) > 1e-4
    lines.append(f'        def Cube "Tray_{t.index:02d}" (')
    lines.append("            customData = {")
    lines.append(f'                string identity = "{t.tray_id}"')
    lines.append(f"                int uSlot = {t.u_slot}")
    lines.append("            }")
    lines.append("        )")
    lines.append("        {")
    lines.append("            double size = 1.0")
    if moves:
      samples = ", ".join(
        f"{fi}: ({rw * 0.5:.4f}, {base_y - s:.4f}, {t.z_center_m:.4f})"
        for fi, s in enumerate(slides)
      )
      lines.append(f"            double3 xformOp:translate.timeSamples = {{ {samples} }}")
      lines.append("            color3f[] primvars:displayColor = [(0.92, 0.52, 0.14)]")
    else:
      lines.append(f"            double3 xformOp:translate = ({rw * 0.5:.4f}, {base_y:.4f}, {t.z_center_m:.4f})")
      lines.append("            color3f[] primvars:displayColor = [(0.24, 0.54, 0.78)]")
    lines.append(f"            float3 xformOp:scale = ({tw:.4f}, {td:.4f}, {th:.4f})")
    lines.append('            uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]')
    lines.append("        }")

  lines.append("    }")
  lines.append("")
  lines.append('    def Scope "Manifolds"')
  lines.append("    {")
  for seg in range(n_nodes):
    z_seg = z_bot + seg * dz
    for side, x_pos, color in (
      ("Supply", man["supply_x_m"], "(0.15, 0.65, 0.95)"),
      ("Return", man["return_x_m"], "(0.90, 0.32, 0.24)"),
    ):
      lines.append(f'        def Cylinder "{side}_Seg_{seg:02d}"')
      lines.append("        {")
      lines.append('            uniform token axis = "Z"')
      lines.append(f"            double height = {dz:.4f}")
      lines.append(f"            double radius = {man_r:.4f}")
      lines.append(f"            double3 xformOp:translate = ({x_pos:.4f}, {man['y_m']:.4f}, {z_seg:.4f})")
      lines.append('            uniform token[] xformOpOrder = ["xformOp:translate"]')
      lines.append(f"            color3f[] primvars:displayColor = [{color}]")
      lines.append("        }")
  lines.append("    }")
  lines.append("}")

  out_path.parent.mkdir(parents=True, exist_ok=True)
  out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
  return out_path


def export_cae_overlay(
  pex: ExtractedRackPhysics,
  sim_result: dict[str, Any],
  out_path: Path,
) -> Path:
  """Export Tex Studio-compatible transient CaeOverlay JSON (matches cae-colormap.ts schema)."""
  frames = sim_result["frames"]
  step = max(1, len(frames) // 90)
  kf = frames[::step]
  if kf[-1]["t_s"] != frames[-1]["t_s"]:
    kf = [*kf, frames[-1]]

  timestamps = [f["t_s"] for f in kf]
  limits = pex.raw["limits"]
  bindings: dict[str, Any] = {}

  for t in pex.trays:
    idx0 = t.index - 1
    prim = f"/RackHotSwap/ComputeTrays/Tray_{t.index:02d}"
    bindings[prim] = {
      "entity_id": t.tray_id,
      "net_id": "TCS_SUPPLY",
      "values": {
        "gpu_tj_c": [f["tray_tj_c"][idx0] for f in kf],
        "flow_lpm": [f["tray_flow_lpm"][idx0] for f in kf],
      },
    }

  for seg in range(pex.manifold_nodes):
    bindings[f"/RackHotSwap/Manifolds/Supply_Seg_{seg:02d}"] = {
      "segment_id": f"supply-seg-{seg:02d}",
      "net_id": "TCS_SUPPLY",
      "values": {
        "pressure_kpa_g": [f["manifold_p_sup_kpa"][seg] for f in kf],
      },
    }
    bindings[f"/RackHotSwap/Manifolds/Return_Seg_{seg:02d}"] = {
      "segment_id": f"return-seg-{seg:02d}",
      "net_id": "TCS_RETURN",
      "values": {
        "pressure_kpa_g": [f["manifold_p_ret_kpa"][seg] for f in kf],
      },
    }

  payload = {
    "schema_version": 1,
    "run_id": sim_result["scenario_id"],
    "mode": "multiphysics-transient",
    "timestamps_s": timestamps,
    "fields": {
      "pressure_kpa_g": {
        "id": "pressure_kpa_g",
        "label": "Manifold Pressure (Water Hammer)",
        "unit": "kPa(g)",
        "colormap": "turbo",
        "range": [50.0, float(limits["max_pressure_kpa_g"])],
        "limit_min": float(limits["min_pressure_kpa_g"]),
        "limit_max": float(limits["max_pressure_kpa_g"]),
        "transient": True,
      },
      "gpu_tj_c": {
        "id": "gpu_tj_c",
        "label": "GPU Junction Temperature",
        "unit": "degC",
        "colormap": "rdylgn_r",
        "range": [25.0, float(limits["max_neighbor_gpu_tj_c"])],
        "limit_max": float(limits["max_neighbor_gpu_tj_c"]),
        "transient": True,
      },
      "flow_lpm": {
        "id": "flow_lpm",
        "label": "Tray Coolant Flow",
        "unit": "L/min",
        "colormap": "viridis",
        "range": [0.0, 10.0],
        "transient": True,
      },
    },
    "bindings": bindings,
  }

  out_path.parent.mkdir(parents=True, exist_ok=True)
  out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
  return out_path


def export_signoff_reports(
  pex_nominal: ExtractedRackPhysics,
  results: list[dict[str, Any]],
  scenarios_meta: dict[str, dict[str, str]],
  out_dir: Path,
) -> tuple[Path, Path]:
  """Export machine-readable signoff-report.json and human-readable signoff-report.md."""
  out_dir.mkdir(parents=True, exist_ok=True)
  summary_rows = []
  for res in results:
    meta = scenarios_meta[res["scenario_id"]]
    c = res["checks"]
    summary_rows.append(
      {
        "scenario_id": res["scenario_id"],
        "scenario_name": res["scenario_name"],
        "category": meta["category"],
        "expected_status": meta["expected_status"],
        "actual_status": res["status"],
        "verdict_matches_expected": res["status"] == meta["expected_status"],
        "wave_speed_m_s": res["wave_speed_m_s"],
        "checks": c,
        "event_count": len(res["events"]),
      }
    )

  json_path = out_dir / "signoff-report.json"
  json_path.write_text(
    json.dumps(
      {
        "schema_version": 1,
        "kind": "tray-hotswap-multiphysics-signoff",
        "pex_nominal": pex_nominal.as_dict(),
        "scenarios": summary_rows,
      },
      indent=2,
      ensure_ascii=False,
    )
    + "\n",
    encoding="utf-8",
  )

  md_lines = [
    "# 计算托盘热插拔多物理场仿真签核报告",
    "",
    f"- **模型基准**：`{pex_nominal.raw['model']}`（18× Compute Tray + 22 节点 316L 竖直歧管 + BMQC 盲插快接头 + CDU 定压差 PID）",
    f"- **几何提取水锤波速（常压/正常含气）**：`{pex_nominal.manifold_wave_speed_m_s:.1f} m/s`；单机柜总容液量：`{pex_nominal.total_rack_coolant_volume_l:.2f} L`",
    "",
    "## 工况矩阵签核总表",
    "",
    "| 工况 | 预期 | 实测 | 波速 (m/s) | 水锤峰值 (kPa) | 最低回压 (kPa) | 邻近最高 Tj (°C) | CDU 压差波动 (kPa) | 安全联锁 |",
    "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
  ]
  for row in summary_rows:
    c = row["checks"]
    badge = "✅ PASS" if row["actual_status"] == "pass" else "❌ FAIL"
    il = "✅ 正常" if c["safety_interlock_clean"]["pass"] else "🚨 触发"
    md_lines.append(
      f"| {row['scenario_name']} | `{row['expected_status']}` | {badge} | "
      f"{row['wave_speed_m_s']:.1f} | {c['water_hammer_pressure']['value']:.1f} / {c['water_hammer_pressure']['limit']:.0f} | "
      f"{c['min_return_pressure_cavitation']['value']:.1f} | {c['neighbor_gpu_max_tj']['value']:.1f} | "
      f"{c['cdu_dp_oscillation']['value']:.1f} | {il} |"
    )

  md_path = out_dir / "signoff-report.md"
  md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
  return json_path, md_path
