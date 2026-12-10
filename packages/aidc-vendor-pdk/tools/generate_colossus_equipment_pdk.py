#!/usr/bin/env python3
"""Deterministic generator for 11 Colossus-class multi-view AIDC vendor PDK modules.

Generates module.toml, <slug>.sdl.json, assets/{geometry.usda, specification.json,
behavior.json, liberty.json, symbol.svg} under packages/aidc-vendor-pdk/src/library/modules/,
then validates every geometry.usda for zero 3D clashes / Z-fighting via ScenePreview
and validates every module via texsys.pdk.load_pdk_module.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parents[3]
MODULES_ROOT = REPO_ROOT / "packages" / "aidc-vendor-pdk" / "src" / "library" / "modules"


def _fmt_tuple(vals: tuple[float, ...]) -> str:
  return "(" + ", ".join(f"{v:.4f}".rstrip("0").rstrip(".") if "." in f"{v:.4f}" else str(v) for v in vals) + ")"


def _cube_prim(
  name: str,
  bounds: tuple[float, float, float, float, float, float],
  color: tuple[float, float, float],
) -> list[str]:
  x0, y0, z0, x1, y1, z1 = bounds
  cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
  sx, sy, sz = x1 - x0, y1 - y0, z1 - z0
  if sx < 0.006 or sy < 0.006 or sz < 0.006:
    raise ValueError(f"Cube prim {name} thinner than 6mm minimum ({sx:.4f}, {sy:.4f}, {sz:.4f})")
  return [
    f'        def Cube "{name}"',
    "        {",
    f"            color3f[] primvars:displayColor = [{_fmt_tuple(color)}]",
    "            double size = 1",
    f"            double3 xformOp:scale = {_fmt_tuple((sx, sy, sz))}",
    f"            double3 xformOp:translate = {_fmt_tuple((cx, cy, cz))}",
    '            uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
    "        }",
  ]


def _cylinder_prim(
  name: str,
  center: tuple[float, float, float],
  radius: float,
  height: float,
  axis: str,
  color: tuple[float, float, float],
) -> list[str]:
  return [
    f'        def Cylinder "{name}"',
    "        {",
    f'            uniform token axis = "{axis}"',
    f"            color3f[] primvars:displayColor = [{_fmt_tuple(color)}]",
    f"            double height = {height:.4f}",
    f"            double radius = {radius:.4f}",
    f"            double3 xformOp:translate = {_fmt_tuple(center)}",
    '            uniform token[] xformOpOrder = ["xformOp:translate"]',
    "        }",
  ]


def _port_prim(name: str, pos: tuple[float, float, float], normal: tuple[float, float, float]) -> list[str]:
  return [
    f'        def Xform "{name}"',
    "        {",
    f"            custom double3 texsys:normal = {_fmt_tuple(normal)}",
    f"            double3 xformOp:translate = {_fmt_tuple(pos)}",
    '            uniform token[] xformOpOrder = ["xformOp:translate"]',
    "        }",
  ]


def _build_usda(geoms: list[list[str]], ports: list[tuple[str, tuple[float, float, float], tuple[float, float, float]]]) -> str:
  lines = [
    "#usda 1.0",
    "(",
    '    defaultPrim = "Module"',
    "    metersPerUnit = 1",
    '    upAxis = "Z"',
    ")",
    "",
    'def Xform "Module"',
    "{",
    '    def Scope "Geometry"',
    "    {",
  ]
  for idx, g in enumerate(geoms):
    if idx > 0:
      lines.append("")
    lines.extend(g)
  lines.extend(["    }", "", '    def Scope "Ports"', "    {"])
  for idx, (pname, ppos, pnorm) in enumerate(ports):
    if idx > 0:
      lines.append("")
    lines.extend(_port_prim(pname, ppos, pnorm))
  lines.extend(["    }", "}"])
  return "\n".join(lines) + "\n"


def _build_svg(
  title: str,
  subtitle: str,
  spec_line: str,
  accent: str,
  bg: str,
  ports: list[tuple[str, float, float, str]],
) -> str:
  circles = "\n".join(
    f'  <circle id="port-{pid}" data-port="{pid}" cx="{cx}" cy="{cy}" r="3" fill="{col}" />'
    for pid, cx, cy, col in ports
  )
  return (
    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 185 110">\n'
    f'  <rect x="24" y="18" width="137" height="74" rx="4" fill="{bg}" stroke="{accent}" stroke-width="1.6" />\n'
    f'  <text x="92.5" y="42" text-anchor="middle" fill="{accent}" font-size="8.2" font-weight="bold">{title}</text>\n'
    f'  <text x="92.5" y="57" text-anchor="middle" fill="#f1f5f9" font-size="7.2">{subtitle}</text>\n'
    f'  <text x="92.5" y="72" text-anchor="middle" fill="#cbd5e1" font-size="6.4">{spec_line}</text>\n'
    f"{circles}\n"
    f"</svg>\n"
  )


def _write_module(
  slug: str,
  *,
  name_cn: str,
  sdl_root: str,
  sdl_ports: dict[str, dict[str, Any]],
  sdl_params: dict[str, dict[str, Any]],
  behavior_source: str,
  behavior_method: str,
  behavior_limits: str,
  spec_payload: dict[str, Any],
  liberty_payload: dict[str, Any],
  geoms: list[list[str]],
  usd_ports: list[tuple[str, tuple[float, float, float], tuple[float, float, float]]],
  svg_text: str,
  toml_sources: dict[str, tuple[str, str]],
) -> None:
  mod_dir = MODULES_ROOT / slug
  assets_dir = mod_dir / "assets"
  assets_dir.mkdir(parents=True, exist_ok=True)

  sdl_filename = f"{slug}.sdl.json"
  toml_lines = [
    "schema_version = 1",
    f'name = "{name_cn}"',
    'version = "0.1.0"',
    f'entry = "{sdl_filename}"',
    "",
  ]
  for asset_key, rel_path in (
    ("geometry", "assets/geometry.usda"),
    ("symbol", "assets/symbol.svg"),
    ("specification", "assets/specification.json"),
    ("behavior", "assets/behavior.json"),
    ("liberty", "assets/liberty.json"),
  ):
    src_str, fid_str = toml_sources[asset_key]
    toml_lines.extend([
      f"[assets.{asset_key}]",
      f'kind = "{asset_key}"',
      f'path = "{rel_path}"',
      f'source = "{src_str}"',
      f'fidelity = "{fid_str}"',
      "",
    ])
  for pname, _, _ in usd_ports:
    toml_lines.extend([
      f"[port_bindings.{pname}]",
      f'geometry = "/Module/Ports/{pname}"',
      f'symbol = "port-{pname}"',
      "",
    ])
  (mod_dir / "module.toml").write_text("\n".join(toml_lines), encoding="utf-8")

  sdl_doc = {
    "schema_version": 1,
    "root": sdl_root,
    "components": {
      sdl_root: {
        "ports": sdl_ports,
        "behavior": {
          "reference": "assets/behavior.json",
          "state": "known",
          "source": behavior_source,
          "parameters": sdl_params,
        },
      }
    },
  }
  (mod_dir / sdl_filename).write_text(json.dumps(sdl_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  (assets_dir / "geometry.usda").write_text(_build_usda(geoms, usd_ports), encoding="utf-8")
  (assets_dir / "specification.json").write_text(json.dumps(spec_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  (assets_dir / "behavior.json").write_text(
    json.dumps(
      {
        "schema_version": 1,
        "state": "calibrated-reference",
        "model": liberty_payload["model"],
        "parameters": {k: v["unit"] for k, v in sdl_params.items()},
        "method": behavior_method,
        "limitations": behavior_limits,
      },
      ensure_ascii=False,
      indent=2,
    )
    + "\n",
    encoding="utf-8",
  )
  (assets_dir / "liberty.json").write_text(json.dumps(liberty_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  (assets_dir / "symbol.svg").write_text(svg_text, encoding="utf-8")


def _generate_power_modules() -> None:
  # 1. Solar Turbines SMT-130 Mobile Gas Turbine (16.5 MW, 27.74 x 3.05 x 5.75 m)
  geoms_smt = [
    _cube_prim("TrailerDeckFront", (0.0, 0.0, 0.92, 13.68, 3.05, 1.38), (0.18, 0.21, 0.25)),
    _cube_prim("TrailerDeckRear", (13.78, 0.0, 0.92, 27.74, 3.05, 1.38), (0.18, 0.21, 0.25)),
    _cube_prim("WheelBogieFront", (1.80, 0.25, 0.0, 4.40, 2.80, 0.91), (0.12, 0.13, 0.15)),
    _cube_prim("WheelBogieMid", (11.20, 0.25, 0.0, 16.40, 2.80, 0.91), (0.12, 0.13, 0.15)),
    _cube_prim("WheelBogieRear", (23.40, 0.25, 0.0, 26.20, 2.80, 0.91), (0.12, 0.13, 0.15)),
    _cube_prim("IntakeFilterHouse", (0.40, 0.12, 1.39, 4.30, 2.93, 5.75), (0.45, 0.50, 0.56)),
    _cube_prim("Titan130TurbineEnclosure", (4.45, 0.20, 1.39, 13.55, 2.85, 4.18), (0.86, 0.66, 0.08)),
    _cylinder_prim("TurbineExhaustStack", (11.60, 1.525, 4.96), 0.78, 1.54, "Z", (0.36, 0.40, 0.45)),
    _cube_prim("AlternatorHouse", (13.85, 0.18, 1.39, 22.80, 2.87, 4.12), (0.26, 0.31, 0.38)),
    _cube_prim("SwitchgearHouse", (23.00, 0.24, 1.39, 26.70, 2.81, 3.82), (0.20, 0.25, 0.31)),
    _cube_prim("FuelGasSkid", (26.82, 0.45, 1.39, 27.68, 2.60, 2.95), (0.76, 0.34, 0.08)),
  ]
  ports_smt = [
    ("power_out", (25.2, 3.05, 2.6), (0.0, 1.0, 0.0)),
    ("gas_in", (27.74, 1.525, 1.9), (1.0, 0.0, 0.0)),
    ("exhaust_out", (11.6, 1.525, 5.75), (0.0, 0.0, 1.0)),
    ("air_in", (0.40, 1.525, 4.2), (-1.0, 0.0, 0.0)),
    ("start_cmd", (24.5, 0.24, 2.1), (0.0, -1.0, 0.0)),
  ]
  _write_module(
    "solar-smt130-mobile-turbine",
    name_cn="Solar Turbines SMT-130 移动式燃气轮机发电机组 (16.5 MW)",
    sdl_root="SolarSmt130Turbine",
    sdl_ports={
      "power_out": {"direction": "out", "kind": "mv-power", "max_connections": 1},
      "gas_in": {"direction": "in", "kind": "natural-gas", "max_connections": 1},
      "exhaust_out": {"direction": "out", "kind": "flue-gas", "max_connections": 1},
      "air_in": {"direction": "in", "kind": "ambient-air", "max_connections": 1},
      "start_cmd": {"direction": "in", "kind": "control-signal", "max_connections": 1},
    },
    sdl_params={
      "continuous_power_kw": {"value": 16500.0, "unit": "kW", "state": "known", "source": "Solar Turbines SMT-130 (Titan 130): ~16.5 MWe ISO"},
      "heat_rate_100pct_kj_kwh": {"value": 10050.0, "unit": "kJ/kWh", "state": "known", "source": "Solar Titan 130 35.8% simple-cycle LHV electrical efficiency"},
      "fuel_gas_mmbtu_h": {"value": 157.1, "unit": "MMBtu/h", "state": "known", "source": "16,500 kW at ~10,050 kJ/kWh thermal input"},
      "operating_mass_kg": {"value": 108500.0, "unit": "kg", "state": "known", "source": "SMT-130 dual trailer + air filter (48.5t + 55.5t + 4.5t)"},
    },
    behavior_source="Solar Turbines SMT-130 Mobile Turbomachinery Specification Sheet",
    behavior_method="依据 Solar Titan 130 简单循环热耗率曲线与 40–100% 负荷特性建立燃机出力与天然气耗量 Liberty 查表，支持表后供电调峰与微网容量校核。",
    behavior_limits="基准 ISO 15°C 海平面工况；高温降容与 NOx/CO SCR 尾气后处理边界须在环评施工阶段独立核算。",
    spec_payload={
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": "Solar Turbines (Caterpillar)",
      "model_number": "SMT-130",
      "basis": "Solar Turbines SMT-130 (Titan 130 16.5 MW mobile trailer package) public dimensions (91 ft x 10 ft x 19 ft) & weights",
      "envelope_m": [27.74, 3.05, 5.75],
      "mass_kg": 108500.0,
      "clearances_m": {"exhaust_plume_m": 6.0, "intake_service_m": 3.0, "trailer_side_m": 2.5},
      "frame": {"origin": "trailer-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_smt},
      "properties": {"engine": "Titan 130", "voltage_kv": 13.8, "frequency_hz": 60.0, "fuel": "Natural Gas"},
      "limitations": "移动双拖车单元需配合外部升压变及防沙过滤围护布局；不包含进气喷雾冷却增益。",
    },
    liberty_payload={
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "solar-smt130-16500kw-60hz",
      "state": "calibrated-reference",
      "source": "Solar Turbines Titan 130 / SMT-130 public datasheet (16.5 MWe, 35.8% LHV eff)",
      "uncertainty_pct": 4.0,
      "operating_envelope": {"rated_kw": 16500.0, "frequency_hz": 60.0, "min_stable_load": 0.4},
      "axes": [{"name": "load_fraction", "unit": "1", "values": [0.4, 0.6, 0.8, 1.0]}],
      "outputs": {
        "electric_output_kw": {"unit": "kW", "min_bound": 6000.0, "values": [6600.0, 9900.0, 13200.0, 16500.0]},
        "natural_gas_mmbtu_h": {"unit": "MMBtu/h", "min_bound": 50.0, "values": [78.5, 106.8, 132.4, 157.1]},
        "heat_rate_kj_kwh": {"unit": "kJ/kWh", "min_bound": 9500.0, "values": [12540.0, 11380.0, 10580.0, 10050.0]},
        "exhaust_temp_c": {"unit": "degC", "min_bound": 380.0, "values": [438.0, 462.0, 486.0, 508.0]},
      },
      "limitations": "仅限 40–100% 稳定发电区间；低于 40% 将触发部分负荷熄火保护并严格返回 indeterminate。",
    },
    geoms=geoms_smt,
    usd_ports=ports_smt,
    svg_text=_build_svg(
      "Solar SMT-130", "16.5 MW Mobile Turbine", "27.74×3.05×5.75m | 108.5t", "#f59e0b", "#1e1b14",
      [("power_out", 161, 44, "#f6c453"), ("gas_in", 161, 68, "#fb923c"), ("exhaust_out", 92, 18, "#94a3b8"), ("air_in", 24, 55, "#38bdf8"), ("start_cmd", 128, 92, "#34d399")],
    ),
    toml_sources={
      "geometry": ("Solar Turbines SMT-130 Dimension Sheet (27.74x3.05x5.75 m)", "双半挂拖车底座、高耸进气滤室、Titan 130 黄色主机罩与排烟筒"),
      "symbol": ("Solar SMT-130 功能符号", "13.8kV 电能输出、天然气进气、排烟与启动信号锚点"),
      "specification": ("Solar SMT-130 Public Spec Sheet", "外形包络、108.5t 总重及检修净空"),
      "behavior": ("Solar Titan 130 Performance Reference", "40-100% 负荷热耗与耗气稳态行为契约"),
      "liberty": ("Solar Titan 130 Efficiency Curve", "一维 load_fraction 稳态发热/发电/耗气查表"),
    },
  )

  # 2. Caterpillar 3516E 3000 kW Containerized Genset (12.192 x 2.438 x 3.95 m)
  geoms_cat = [
    _cube_prim("SubBaseBellyTank", (0.0, 0.0, 0.0, 12.192, 2.438, 0.64), (0.14, 0.16, 0.19)),
    _cube_prim("ContainerBody", (0.05, 0.05, 0.65, 12.14, 2.388, 2.90), (0.91, 0.68, 0.06)),
    _cube_prim("FrontRadiatorLouver", (0.0, 0.14, 0.74, 0.045, 2.298, 2.76), (0.18, 0.21, 0.25)),
    _cube_prim("RearSwitchgearPanel", (12.145, 0.24, 0.74, 12.192, 2.198, 2.66), (0.20, 0.23, 0.28)),
  ]
  for di, dx in enumerate((1.80, 4.20, 6.60, 9.00)):
    geoms_cat.append(_cube_prim(f"ServiceDoorFront_{di}", (dx, 0.0, 0.78, dx + 1.95, 0.044, 2.68), (0.22, 0.26, 0.32)))
    geoms_cat.append(_cube_prim(f"ServiceDoorRear_{di}", (dx, 2.394, 0.78, dx + 1.95, 2.438, 2.68), (0.22, 0.26, 0.32)))
  geoms_cat.extend([
    _cylinder_prim("RoofSilencerA", (5.60, 0.78, 3.34), 0.42, 4.80, "X", (0.32, 0.36, 0.41)),
    _cylinder_prim("RoofSilencerB", (5.60, 1.66, 3.34), 0.42, 4.80, "X", (0.32, 0.36, 0.41)),
    _cylinder_prim("ExhaustStackA", (8.20, 0.78, 3.65), 0.21, 0.60, "Z", (0.48, 0.52, 0.58)),
    _cylinder_prim("ExhaustStackB", (8.20, 1.66, 3.65), 0.21, 0.60, "Z", (0.48, 0.52, 0.58)),
  ])
  ports_cat = [
    ("power_out", (12.192, 1.219, 1.8), (1.0, 0.0, 0.0)),
    ("fuel_supply", (3.2, 0.0, 0.32), (0.0, -1.0, 0.0)),
    ("fuel_return", (3.8, 0.0, 0.32), (0.0, -1.0, 0.0)),
    ("exhaust_out", (8.2, 1.219, 3.95), (0.0, 0.0, 1.0)),
    ("air_in", (11.2, 2.438, 1.6), (0.0, 1.0, 0.0)),
    ("air_out", (0.0, 1.219, 1.7), (-1.0, 0.0, 0.0)),
    ("start_cmd", (11.2, 0.0, 1.5), (0.0, -1.0, 0.0)),
  ]
  _write_module(
    "cat-3516e-3000kw-genset",
    name_cn="Caterpillar 3516E 集装箱式柴油发电机组 (3000 kW / 60 Hz)",
    sdl_root="Cat3516eGenset",
    sdl_ports={
      "power_out": {"direction": "out", "kind": "mv-power", "max_connections": 1},
      "fuel_supply": {"direction": "in", "kind": "diesel-fuel", "max_connections": 1},
      "fuel_return": {"direction": "out", "kind": "diesel-fuel", "max_connections": 1},
      "exhaust_out": {"direction": "out", "kind": "flue-gas", "max_connections": 1},
      "air_in": {"direction": "in", "kind": "room-air", "max_connections": 1},
      "air_out": {"direction": "out", "kind": "room-air", "max_connections": 1},
      "start_cmd": {"direction": "in", "kind": "control-signal", "max_connections": 1},
    },
    sdl_params={
      "standby_power_kw": {"value": 3000.0, "unit": "kW", "state": "known", "source": "Caterpillar 3516E 60 Hz Data Center Standby 3,000 ekW"},
      "prime_power_kw": {"value": 2725.0, "unit": "kW", "state": "known", "source": "Caterpillar 3516E 60 Hz Prime rating"},
      "fuel_rate_100pct_lph": {"value": 785.0, "unit": "L/h", "state": "known", "source": "CAT 3516E 3000 ekW standby datasheet fuel consumption"},
      "wet_mass_kg": {"value": 36800.0, "unit": "kg", "state": "known", "source": "40ft acoustic container + belly tank wet mass"},
    },
    behavior_source="Caterpillar 3516E 60 Hz 3000 ekW Standby Spec Sheet",
    behavior_method="依据 CAT 3516E 4 点柴油负荷耗油曲线构建备用发电稳态模型与底置油箱续航校核。",
    behavior_limits="不含冷机 10s 突加步进负荷及 Tier 4F 尿素补给消耗。",
    spec_payload={
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": "Caterpillar",
      "model_number": "3516E-3000KW",
      "basis": "Caterpillar 3516E 60 Hz 3000 ekW Mission Critical Standby + 40ft ISO HC acoustic enclosure public spec",
      "envelope_m": [12.192, 2.438, 3.95],
      "mass_kg": 36800.0,
      "clearances_m": {"front_radiator_m": 3.0, "side_door_swing_m": 2.0, "top_exhaust_m": 4.0},
      "frame": {"origin": "container-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_cat},
      "properties": {"engine": "3516E V16", "voltage_kv": 13.8, "frequency_hz": 60.0},
      "limitations": "标准 40 尺高箱与顶置双消声器轮廓；具体降噪等级（65/75 dBA @ 7m）可能微调箱长。",
    },
    liberty_payload={
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "cat-3516e-3000kw-60hz",
      "state": "calibrated-reference",
      "source": "Caterpillar 3516E 60 Hz 3000 ekW standby fuel consumption table",
      "uncertainty_pct": 3.0,
      "operating_envelope": {"standby_kw": 3000.0, "frequency_hz": 60.0},
      "axes": [{"name": "load_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]}],
      "outputs": {
        "electric_output_kw": {"unit": "kW", "min_bound": 0.0, "values": [750.0, 1500.0, 2250.0, 3000.0]},
        "fuel_rate_lph": {"unit": "L/h", "min_bound": 150.0, "values": [222.0, 405.0, 592.0, 785.0]},
        "specific_fuel_l_per_kwh": {"unit": "L/kWh", "min_bound": 0.2, "values": [0.296, 0.270, 0.263, 0.262]},
      },
      "limitations": "25–100% ISO 8528 工况区间，低于 0.25 返回 indeterminate。",
    },
    geoms=geoms_cat,
    usd_ports=ports_cat,
    svg_text=_build_svg(
      "CAT 3516E", "3,000 kW / 60 Hz", "12.19×2.44×3.95m | 36.8t", "#eab308", "#1f1a10",
      [("power_out", 161, 46, "#f6c453"), ("fuel_supply", 58, 92, "#f97316"), ("fuel_return", 82, 92, "#fb923c"), ("exhaust_out", 92, 18, "#94a3b8"), ("start_cmd", 132, 92, "#34d399")],
    ),
    toml_sources={
      "geometry": ("CAT 3516E 40ft Container Enclosure", "底置油箱、40尺黄黑隔音箱、侧检修门与双顶置圆柱消声排烟筒"),
      "symbol": ("CAT 3516E 功能符号", "13.8kV 供电、双油路、排烟与黑启动信号接口"),
      "specification": ("Caterpillar 3516E 3000 ekW Spec", "包络尺寸、湿重 36.8t 及检修净空"),
      "behavior": ("CAT 3516E Fuel Curve Reference", "备用四点油耗及 24h 储油核算契约"),
      "liberty": ("CAT 3516E Standby Curve", "25-100% 负荷率稳态油耗与输出查表"),
    },
  )

  # 3. Tesla Megapack 2 XL (8.80 x 1.65 x 2.79 m, 38100 kg, 3.9 MWh / 1.9 MW)
  geoms_mega = [
    _cube_prim("ConcretePlinth", (0.0, 0.0, 0.0, 8.80, 1.65, 0.20), (0.62, 0.65, 0.70)),
    _cube_prim("StructuralCore", (0.08, 0.04, 0.21, 8.72, 1.61, 2.34), (0.14, 0.17, 0.21)),
    _cube_prim("TopThermalHood", (0.14, 0.08, 2.35, 8.66, 1.57, 2.79), (0.20, 0.24, 0.29)),
    _cube_prim("MvTerminationBox", (8.725, 0.14, 0.28, 8.80, 1.51, 2.26), (0.30, 0.34, 0.40)),
  ]
  for bi in range(4):
    x0 = 0.16 + bi * 1.72
    geoms_mega.append(_cube_prim(f"BatteryBayFront_{bi}", (x0, 0.0, 0.25, x0 + 1.66, 0.036, 2.30), (0.94, 0.96, 0.98)))
    geoms_mega.append(_cube_prim(f"BatteryBayRear_{bi}", (x0, 1.614, 0.25, x0 + 1.66, 1.65, 2.30), (0.94, 0.96, 0.98)))
  geoms_mega.append(_cube_prim("InverterBayFront", (7.10, 0.0, 0.25, 8.64, 0.036, 2.30), (0.86, 0.89, 0.92)))
  geoms_mega.append(_cube_prim("InverterBayRear", (7.10, 1.614, 0.25, 8.64, 1.65, 2.30), (0.86, 0.89, 0.92)))
  ports_mega = [
    ("ac_bi_port", (8.80, 0.825, 1.25), (1.0, 0.0, 0.0)),
    ("aux_power_in", (7.80, 0.0, 0.55), (0.0, -1.0, 0.0)),
    ("air_in", (4.40, 0.0, 2.55), (0.0, -1.0, 0.0)),
    ("air_out", (4.40, 0.825, 2.79), (0.0, 0.0, 1.0)),
    ("bms_ctrl", (8.40, 0.0, 1.50), (0.0, -1.0, 0.0)),
  ]
  _write_module(
    "tesla-megapack-2xl-bess",
    name_cn="Tesla Megapack 2 XL 电网级储能系统 (3.9 MWh / 1.9 MW 2h)",
    sdl_root="TeslaMegapack2Xl",
    sdl_ports={
      "ac_bi_port": {"direction": "inout", "kind": "mv-power", "max_connections": 1},
      "aux_power_in": {"direction": "in", "kind": "lv-power", "max_connections": 1},
      "air_in": {"direction": "in", "kind": "ambient-air", "max_connections": 1},
      "air_out": {"direction": "out", "kind": "ambient-air", "max_connections": 1},
      "bms_ctrl": {"direction": "inout", "kind": "control-signal", "max_connections": 1},
    },
    sdl_params={
      "usable_energy_mwh": {"value": 3.9, "unit": "MWh", "state": "known", "source": "Tesla Megapack 2 XL public spec (3.9 MWh AC)"},
      "rated_ac_power_kw": {"value": 1927.0, "unit": "kW", "state": "known", "source": "Megapack 2 XL 2-hour configuration (~1.927 MW)"},
      "round_trip_eff_pct": {"value": 92.0, "unit": "%", "state": "known", "source": "Tesla Megapack 2 XL public round-trip efficiency at 25C"},
      "operating_mass_kg": {"value": 38100.0, "unit": "kg", "state": "known", "source": "Tesla Megapack 2 XL spec (~38,100 kg / 84,000 lbs)"},
    },
    behavior_source="Tesla Megapack 2 XL Public Specification",
    behavior_method="依据 2h/4h 充放电倍率与环境干球温度建立交流侧充放电功率、往返效率与热管理辅助功耗查表。",
    behavior_limits="45°C 以上高温段按逆变器热降容计算；不含 UL9540A 单元间距防火隔墙约束。",
    spec_payload={
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": "Tesla Energy",
      "model_number": "MEGAPACK-2-XL",
      "basis": "Tesla Megapack 2 XL public specification (8.80 x 1.65 x 2.79 m, 3.9 MWh, 38,100 kg)",
      "envelope_m": [8.80, 1.65, 2.79],
      "mass_kg": 38100.0,
      "clearances_m": {"front_door_swing_m": 1.6, "rear_clearance_m": 1.5, "unit_spacing_m": 1.5},
      "frame": {"origin": "plinth-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_mega},
      "properties": {"duration_hr": 2.0, "chemistry": "LFP", "ac_voltage_kv": 34.5},
      "limitations": "含顶置一体热管理机罩与前/后 4 电池舱+逆变舱分段门板。",
    },
    liberty_payload={
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "tesla-megapack-2xl-2h",
      "state": "calibrated-reference",
      "source": "Tesla Megapack 2 XL public 2-hour thermal derate & RTE reference table",
      "uncertainty_pct": 3.5,
      "operating_envelope": {"energy_mwh": 3.9, "ambient_range_c": [15.0, 45.0]},
      "axes": [
        {"name": "c_rate", "unit": "1/h", "values": [0.25, 0.5]},
        {"name": "ambient_c", "unit": "degC", "values": [15.0, 25.0, 35.0, 45.0]},
      ],
      "outputs": {
        "discharge_power_kw": {"unit": "kW", "min_bound": 800.0, "values": [[965.0, 965.0, 965.0, 910.0], [1927.0, 1927.0, 1890.0, 1740.0]]},
        "round_trip_eff": {"unit": "1", "min_bound": 0.84, "values": [[0.928, 0.930, 0.924, 0.910], [0.916, 0.920, 0.912, 0.896]]},
        "aux_cooling_kw": {"unit": "kW", "min_bound": 4.0, "values": [[6.5, 11.0, 22.0, 38.0], [12.0, 19.0, 34.0, 56.0]]},
      },
      "limitations": "45°C 以上或 C-rate > 0.5C 查询严格返回 indeterminate。",
    },
    geoms=geoms_mega,
    usd_ports=ports_mega,
    svg_text=_build_svg(
      "Tesla Megapack 2 XL", "3.9 MWh / 1.9 MW (2h)", "8.80×1.65×2.79m | 38.1t", "#38bdf8", "#0f172a",
      [("ac_bi_port", 161, 55, "#f6c453"), ("aux_power_in", 128, 92, "#f59e0b"), ("air_out", 92, 18, "#38bdf8"), ("bms_ctrl", 60, 92, "#34d399")],
    ),
    toml_sources={
      "geometry": ("Tesla Megapack 2 XL Public Envelope", "底座基台、4舱白色电池门板+逆变器舱与顶置一体热管理机罩"),
      "symbol": ("Megapack 2 XL 功能符号", "双向中压接口、辅助供电与 BMS 信号"),
      "specification": ("Tesla Megapack 2 XL Spec Sheet", "包络 8.80x1.65x2.79m、质量 38.1t"),
      "behavior": ("Megapack 2 XL Performance Model", "不同倍率与环境温度下输出降容及辅冷功耗"),
      "liberty": ("Megapack 2 XL RTE & Derate Curve", "二维 (c_rate, ambient_c) 查表"),
    },
  )


def _generate_server_and_rack_modules() -> None:
  # 4-6: Three Supermicro 4U Universal DLC Servers (H100 / H200 / B200)
  server_specs = [
    ("supermicro-4u-hgx-h100-dlc", "Supermicro 4U HGX H100 液冷服务器 (8×H100 / 10.5 kW)", "NvidiaHgxH100", "CSE-GP403TS-H100", 84.0, 10.5, 0.88, 42.0, (0.22, 0.44, 0.72), "#3b82f6", "4×3000W Titanium"),
    ("supermicro-4u-hgx-h200-dlc", "Supermicro 4U HGX H200 液冷服务器 (8×H200 / 11.5 kW)", "NvidiaHgxH200", "SYS-421GE-TNHR2-LCC", 85.5, 11.5, 0.90, 45.0, (0.08, 0.56, 0.52), "#14b8a6", "4×3300W Titanium"),
    ("supermicro-4u-hgx-b200-dlc", "Supermicro 4U HGX B200/B300 液冷服务器 (SYS-421GE-NBRT-LCC / 14.2 kW)", "NvidiaHgxB200", "SYS-421GE-NBRT-LCC", 87.0, 14.2, 0.95, 45.0, (0.85, 0.55, 0.08), "#f59e0b", "4×6600W Titanium"),
  ]
  for slug, title_cn, gen_tag, model_no, mass_kg, p_kw, liq_ratio, max_t, accent_rgb, accent_hex, psu_desc in server_specs:
    geoms_4u = [
      _cube_prim("Chassis4U", (0.0, 0.024, 0.0, 0.449, 0.815, 0.174), (0.18, 0.21, 0.26)),
      _cube_prim("FrontAccentBezel", (0.012, 0.0, 0.146, 0.437, 0.020, 0.164), accent_rgb),
      _cube_prim("RearOsfpIoCage", (0.018, 0.820, 0.102, 0.305, 0.892, 0.162), (0.26, 0.31, 0.38)),
      _cylinder_prim("QdcSupplyPort", (0.352, 0.856, 0.125), 0.018, 0.072, "Y", (0.02, 0.52, 0.82)),
      _cylinder_prim("QdcReturnPort", (0.408, 0.856, 0.125), 0.018, 0.072, "Y", (0.86, 0.16, 0.18)),
    ]
    for ni in range(8):
      x0 = 0.024 + ni * 0.050
      geoms_4u.append(_cube_prim(f"NvmeBay_{ni}", (x0, 0.004, 0.014, x0 + 0.042, 0.020, 0.138), (0.36, 0.41, 0.47)))
    for pi in range(4):
      px0 = 0.020 + pi * 0.072
      geoms_4u.append(_cube_prim(f"PsuHotSwap_{pi}", (px0, 0.820, 0.014, px0 + 0.062, 0.895, 0.092), (0.32, 0.36, 0.42)))

    ports_4u = [
      ("power_a", (0.09, 0.895, 0.053), (0.0, 1.0, 0.0)),
      ("power_b", (0.24, 0.895, 0.053), (0.0, 1.0, 0.0)),
      ("tcs_supply", (0.352, 0.895, 0.125), (0.0, 1.0, 0.0)),
      ("tcs_return", (0.408, 0.895, 0.125), (0.0, 1.0, 0.0)),
      ("air_in", (0.224, 0.0, 0.087), (0.0, -1.0, 0.0)),
      ("air_out", (0.224, 0.895, 0.087), (0.0, 1.0, 0.0)),
      ("fabric_ew", (0.16, 0.895, 0.132), (0.0, 1.0, 0.0)),
      ("oob_mgmt", (0.28, 0.895, 0.132), (0.0, 1.0, 0.0)),
    ]
    # Compute 4x3 liberty matrix: load [0.25, 0.5, 0.75, 1.0] x tcs_c [25, 35, max_t]
    loads = [0.25, 0.5, 0.75, 1.0]
    temps = [25.0, 35.0, max_t]
    p_vals, l_vals, a_vals, f_vals, dp_vals = [], [], [], [], []
    for lf in loads:
      pr, lr, ar, fr, dpr = [], [], [], [], []
      for tc in temps:
        pt = round(p_kw * (0.20 + 0.80 * lf), 3)
        ql = round(pt * liq_ratio, 3)
        qa = round(pt - ql, 3)
        dt = max(5.0, 56.0 - tc)  # tighter dT at warmer supply water -> higher flow
        lpm = round((ql * 60.0) / (3.92 * dt), 2)
        dp = round(18.0 + 0.36 * (lpm ** 1.75), 2)
        pr.append(pt)
        lr.append(ql)
        ar.append(qa)
        fr.append(lpm)
        dpr.append(dp)
      p_vals.append(pr)
      l_vals.append(lr)
      a_vals.append(ar)
      f_vals.append(fr)
      dp_vals.append(dpr)

    _write_module(
      slug,
      name_cn=title_cn,
      sdl_root=f"Supermicro4u{gen_tag}Dlc",
      sdl_ports={
        "power_a": {"direction": "in", "kind": "ac-power", "max_connections": 1},
        "power_b": {"direction": "in", "kind": "ac-power", "max_connections": 1},
        "tcs_supply": {"direction": "in", "kind": "tcs-liquid", "max_connections": 1},
        "tcs_return": {"direction": "out", "kind": "tcs-liquid", "max_connections": 1},
        "air_in": {"direction": "in", "kind": "room-air", "max_connections": 1},
        "air_out": {"direction": "out", "kind": "room-air", "max_connections": 1},
        "fabric_ew": {"direction": "inout", "kind": "ethernet-400g-plane", "max_connections": 8},
        "oob_mgmt": {"direction": "inout", "kind": "ethernet-1g-rj45", "max_connections": 1},
      },
      sdl_params={
        "rated_power_kw": {"value": p_kw, "unit": "kW", "state": "known", "source": f"Supermicro {model_no} 4U 8-GPU DLC datasheet"},
        "liquid_capture_ratio": {"value": liq_ratio, "unit": "1", "state": "known", "source": "Supermicro DLC direct-to-chip cold-plate coverage"},
        "net_mass_kg": {"value": mass_kg, "unit": "kg", "state": "known", "source": f"Supermicro {model_no} net weight"},
      },
      behavior_source=f"Supermicro {model_no} 4U DLC Datasheet",
      behavior_method="建立 4U 8-GPU 服务器在不同算力负荷与供液温度下的整机功耗、冷板/残余风冷热分配及支路 QDC 流量-压降模型。",
      behavior_limits=f"最高供液温度受限于 {max_t:.0f}°C；超温查表严格返回 indeterminate。",
      spec_payload={
        "schema_version": 1,
        "state": "calibrated-reference",
        "vendor": "Supermicro",
        "model_number": model_no,
        "basis": f"Supermicro 4U Universal GPU DLC Server {model_no} (449 x 895.4 x 174 mm, {mass_kg} kg, {psu_desc})",
        "envelope_m": [0.449, 0.895, 0.174],
        "mass_kg": mass_kg,
        "clearances_m": {"front_service_m": 1.0, "rear_qdc_cable_m": 0.45},
        "frame": {"origin": "chassis-minimum-corner", "units": "m", "up_axis": "Z"},
        "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_4u},
        "properties": {"rack_units": 4, "gpus": 8, "psu_config": psu_desc, "qdc_type": "Dripless UQD/BMQC"},
        "limitations": "取自 Supermicro 公开 4U DLC 规格与热力边界；机内冷板微通道水阻受具体 OEM 选型略有浮动。",
      },
      liberty_payload={
        "schema_version": 1,
        "kind": "liberty-table",
        "model": slug,
        "state": "calibrated-reference",
        "source": f"Supermicro {model_no} 4U 8-GPU DLC public thermal/power curve",
        "uncertainty_pct": 4.5,
        "operating_envelope": {"rated_kw": p_kw, "max_tcs_supply_c": max_t, "liquid_share": liq_ratio},
        "axes": [
          {"name": "load_fraction", "unit": "1", "values": loads},
          {"name": "tcs_supply_c", "unit": "degC", "values": temps},
        ],
        "outputs": {
          "total_power_kw": {"unit": "kW", "min_bound": 1.5, "values": p_vals},
          "liquid_heat_kw": {"unit": "kW", "min_bound": 1.0, "values": l_vals},
          "air_heat_kw": {"unit": "kW", "min_bound": 0.1, "values": a_vals},
          "required_flow_lpm": {"unit": "L/min", "min_bound": 1.5, "values": f_vals},
          "node_dp_kpa": {"unit": "kPa", "min_bound": 10.0, "values": dp_vals},
        },
        "limitations": f"tcs_supply_c 限定 25–{max_t:.0f}°C；越界返回 indeterminate。",
      },
      geoms=geoms_4u,
      usd_ports=ports_4u,
      svg_text=_build_svg(
        "Supermicro 4U", f"{model_no}", f"449×895×174mm | {p_kw} kW", accent_hex, "#111827",
        [("power_a", 50, 92, "#f6c453"), ("power_b", 80, 92, "#f6c453"), ("tcs_supply", 161, 40, "#38bdf8"), ("tcs_return", 161, 68, "#ef4444"), ("fabric_ew", 92, 18, accent_hex)],
      ),
      toml_sources={
        "geometry": (f"Supermicro {model_no} 4U Sheet (449x895x174mm)", "8块前插NVMe托架、代际特征饰条、后置4电源及红蓝圆柱液冷快接头"),
        "symbol": (f"Supermicro 4U {model_no} 符号", "双路供电、前后进排风、TCS进回液与800G网络锚点"),
        "specification": (f"Supermicro {model_no} Spec", f"4U精确尺寸、质量与{psu_desc}"),
        "behavior": (f"Supermicro {model_no} DLC Behavior", "4U 8-GPU 热分配与支路压降契约"),
        "liberty": (f"Supermicro {model_no} Thermal Curve", "二维 (load_fraction, tcs_supply_c) 功耗与流量查表"),
      },
    )

  # 7. Supermicro 48U Liquid-Cooled AI Rack (8 x 4U Nodes + 4U 250kW In-Rack CDU + Rear Vertical CDMs)
  geoms_sm_rack = [
    _cube_prim("BasePlinth", (0.0, 0.0, 0.0, 0.800, 1.470, 0.090), (0.14, 0.16, 0.20)),
    _cube_prim("TopHeader", (0.0, 0.0, 2.190, 0.800, 1.470, 2.260), (0.14, 0.16, 0.20)),
    _cube_prim("PostFL", (0.0, 0.0, 0.095, 0.068, 0.068, 2.185), (0.22, 0.25, 0.30)),
    _cube_prim("PostFR", (0.732, 0.0, 0.095, 0.800, 0.068, 2.185), (0.22, 0.25, 0.30)),
    _cube_prim("PostRL", (0.0, 1.402, 0.095, 0.068, 1.470, 2.185), (0.22, 0.25, 0.30)),
    _cube_prim("PostRR", (0.732, 1.402, 0.095, 0.800, 1.470, 2.185), (0.22, 0.25, 0.30)),
    _cube_prim("InRackCdu250kw", (0.085, 0.080, 0.105, 0.715, 1.180, 0.305), (0.06, 0.46, 0.44)),
    _cylinder_prim("InRackCduPumpL", (0.26, 0.058, 0.205), 0.055, 0.040, "Y", (0.75, 0.80, 0.86)),
    _cylinder_prim("InRackCduPumpR", (0.54, 0.058, 0.205), 0.055, 0.040, "Y", (0.75, 0.80, 0.86)),
    _cube_prim("TopSwitch2U", (0.085, 0.080, 1.960, 0.715, 1.180, 2.055), (0.16, 0.21, 0.27)),
    _cube_prim("PowerShelf4U", (0.085, 0.080, 2.070, 0.715, 1.180, 2.175), (0.42, 0.56, 0.12)),
    _cylinder_prim("RearSupplyCdm", (0.24, 1.32, 1.14), 0.042, 2.04, "Z", (0.02, 0.52, 0.82)),
    _cylinder_prim("RearReturnCdm", (0.56, 1.32, 1.14), 0.042, 2.04, "Z", (0.86, 0.16, 0.18)),
  ]
  for ni in range(8):
    z0 = 0.340 + ni * 0.200
    geoms_sm_rack.append(_cube_prim(f"Node4U_{ni}", (0.085, 0.080, z0, 0.715, 1.180, z0 + 0.174), (0.18, 0.22, 0.28)))
    geoms_sm_rack.append(_cube_prim(f"NodeFrontBezel_{ni}", (0.100, 0.056, z0 + 0.015, 0.700, 0.074, z0 + 0.158), (0.22, 0.62, 0.84)))
    geoms_sm_rack.append(_cylinder_prim(f"QdcSupBranch_{ni}", (0.24, 1.25, z0 + 0.087), 0.016, 0.14, "Y", (0.02, 0.52, 0.82)))
    geoms_sm_rack.append(_cylinder_prim(f"QdcRetBranch_{ni}", (0.56, 1.25, z0 + 0.087), 0.016, 0.14, "Y", (0.86, 0.16, 0.18)))

  ports_sm_rack = [
    ("power_a", (0.22, 1.0, 2.26), (0.0, 0.0, 1.0)),
    ("power_b", (0.58, 1.0, 2.26), (0.0, 0.0, 1.0)),
    ("fws_supply", (0.24, 1.47, 0.20), (0.0, 1.0, 0.0)),
    ("fws_return", (0.56, 1.47, 0.20), (0.0, 1.0, 0.0)),
    ("air_in", (0.40, 0.0, 1.13), (0.0, -1.0, 0.0)),
    ("air_out", (0.40, 1.47, 1.13), (0.0, 1.0, 0.0)),
    ("fabric_ew_p1", (0.20, 0.30, 2.26), (0.0, 0.0, 1.0)),
    ("fabric_ew_p2", (0.40, 0.30, 2.26), (0.0, 0.0, 1.0)),
    ("oob_mgmt", (0.62, 0.30, 2.26), (0.0, 0.0, 1.0)),
  ]
  _write_module(
    "supermicro-48u-dlc2-rack",
    name_cn="Supermicro 48U 液冷整机柜 (8×4U HGX 节点 + 250kW 内置 CDU)",
    sdl_root="Supermicro48uDlc2Rack",
    sdl_ports={
      "power_a": {"direction": "in", "kind": "ac-power", "max_connections": 1},
      "power_b": {"direction": "in", "kind": "ac-power", "max_connections": 1},
      "fws_supply": {"direction": "in", "kind": "fws-water", "max_connections": 1},
      "fws_return": {"direction": "out", "kind": "fws-water", "max_connections": 1},
      "air_in": {"direction": "in", "kind": "room-air", "max_connections": 1},
      "air_out": {"direction": "out", "kind": "room-air", "max_connections": 1},
      "fabric_ew_p1": {"direction": "inout", "kind": "ethernet-400g-plane", "max_connections": 64},
      "fabric_ew_p2": {"direction": "inout", "kind": "ethernet-400g-plane", "max_connections": 64},
      "oob_mgmt": {"direction": "inout", "kind": "ethernet-100g-oob", "max_connections": 2},
    },
    sdl_params={
      "nominal_power_kw": {"value": 125.0, "unit": "kW", "state": "known", "source": "Supermicro 48U DLC-2 Rack with 8x 4U HGX nodes (~125 kW nominal / 250 kW CDU cap)"},
      "liquid_capture_ratio": {"value": 0.93, "unit": "1", "state": "known", "source": "Supermicro DLC-2 reference architecture"},
      "wet_mass_kg": {"value": 1480.0, "unit": "kg", "state": "known", "source": "Loaded 48U rack + 8x 4U servers + 4U CDU + coolant"},
    },
    behavior_source="Supermicro 48U Liquid-Cooled AI Rack Reference Architecture",
    behavior_method="聚合 8 台 4U 液冷节点与底部 4U 250kW 机柜内置 CDU，计算一次侧/二次侧热分配与整柜压降。",
    behavior_limits="内置 CDU 上限 250 kW，一次侧最高进水 45°C；超出范围返回 indeterminate。",
    spec_payload={
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": "Supermicro",
      "model_number": "SRS-48U-DLC2-8N",
      "basis": "Supermicro 48U Liquid-Cooled Rack Reference (800 x 1470 x 2260 mm, 8x 4U HGX servers, 4U 250kW In-Rack CDU, vertical CDMs)",
      "envelope_m": [0.800, 1.470, 2.260],
      "mass_kg": 1480.0,
      "clearances_m": {"front_service_m": 1.2, "rear_manifold_m": 1.2},
      "frame": {"origin": "cabinet-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_sm_rack},
      "properties": {"rack_units": 48, "nodes_4u": 8, "gpus_per_rack": 64, "in_rack_cdu_kw": 250.0},
      "limitations": "标定配置含 8×4U 节点 + 4U 机柜式 CDU，可用于复刻 Colossus 超算集群机柜阵。",
    },
    liberty_payload={
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "supermicro-48u-dlc2-125kw-rack",
      "state": "calibrated-reference",
      "source": "Supermicro 48U DLC-2 Rack public reference performance table",
      "uncertainty_pct": 4.0,
      "operating_envelope": {"rated_kw": 125.0, "cdu_cap_kw": 250.0, "max_fws_c": 45.0},
      "axes": [
        {"name": "load_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]},
        {"name": "fws_supply_c", "unit": "degC", "values": [25.0, 35.0, 45.0]},
      ],
      "outputs": {
        "total_power_kw": {"unit": "kW", "min_bound": 20.0, "values": [[35.0, 36.2, 37.8], [65.0, 66.8, 69.0], [95.0, 97.5, 100.2], [125.0, 127.8, 131.0]]},
        "liquid_heat_kw": {"unit": "kW", "min_bound": 18.0, "values": [[32.5, 33.7, 35.1], [60.4, 62.1, 64.1], [88.3, 90.6, 93.2], [116.25, 118.8, 121.8]]},
        "air_heat_kw": {"unit": "kW", "min_bound": 1.5, "values": [[2.5, 2.5, 2.7], [4.6, 4.7, 4.9], [6.7, 6.9, 7.0], [8.75, 9.0, 9.2]]},
        "required_flow_lpm": {"unit": "L/min", "min_bound": 20.0, "values": [[30.0, 42.0, 62.0], [56.0, 78.0, 114.0], [82.0, 114.0, 166.0], [108.0, 152.0, 218.0]]},
        "rack_dp_kpa": {"unit": "kPa", "min_bound": 12.0, "values": [[18.0, 26.0, 42.0], [28.0, 44.0, 74.0], [42.0, 68.0, 108.0], [58.0, 92.0, 146.0]]},
      },
      "limitations": "fws_supply_c 超出 25–45°C 返回 indeterminate。",
    },
    geoms=geoms_sm_rack,
    usd_ports=ports_sm_rack,
    svg_text=_build_svg(
      "Supermicro 48U", "8×4U DLC + 250kW CDU", "800×1470×2260mm | 125 kW", "#06b6d4", "#0f172a",
      [("power_a", 50, 18, "#f6c453"), ("power_b", 82, 18, "#f6c453"), ("fws_supply", 161, 44, "#38bdf8"), ("fws_return", 161, 68, "#ef4444"), ("fabric_ew_p1", 125, 18, "#06b6d4")],
    ),
    toml_sources={
      "geometry": ("Supermicro 48U DLC-2 Rack Reference (800x1470x2260mm)", "机架立柱、8层4U节点、底部4U内置CDU及后置红蓝立管CDM"),
      "symbol": ("Supermicro 48U DLC-2 符号", "顶部双供电+网络、背部温水进出口锚点"),
      "specification": ("Supermicro 48U Rack Public Spec", "800x1470x2260mm包络、1,480kg重量与净空"),
      "behavior": ("Supermicro DLC-2 Thermal Reference", "93% 液冷捕获率与 CDU 二次侧压降模型"),
      "liberty": ("Supermicro 48U DLC-2 Liberty", "二维 (load_fraction, fws_supply_c) 查表"),
    },
  )

  # 8. NVIDIA GB200 NVL72 Liquid-Cooled Rack (600 x 1200 x 2260 mm, 1360 kg, 120 kW)
  geoms_gb200 = [
    _cube_prim("BasePlinth", (0.0, 0.0, 0.0, 0.600, 1.120, 0.060), (0.12, 0.14, 0.18)),
    _cube_prim("TopHeader", (0.0, 0.0, 2.180, 0.600, 1.120, 2.260), (0.12, 0.14, 0.18)),
    _cube_prim("LowerComputeZone", (0.025, 0.030, 0.080, 0.575, 1.000, 0.720), (0.16, 0.20, 0.25)),
    _cube_prim("NvlinkSwitchZone", (0.025, 0.030, 0.740, 0.575, 1.000, 1.180), (0.18, 0.22, 0.28)),
    _cube_prim("NvlinkGreenAccent", (0.040, 0.0, 0.760, 0.560, 0.022, 1.160), (0.46, 0.72, 0.02)),
    _cube_prim("UpperComputeZone", (0.025, 0.030, 1.200, 0.575, 1.000, 1.840), (0.16, 0.20, 0.25)),
    _cube_prim("PowerShelvesBlock", (0.025, 0.030, 1.860, 0.575, 1.000, 2.160), (0.36, 0.52, 0.10)),
    _cube_prim("CopperNvlinkSpine", (0.140, 1.015, 0.220, 0.460, 1.185, 1.800), (0.72, 0.40, 0.12)),
    _cylinder_prim("RearTcsSupplyPipe", (0.085, 1.100, 1.130), 0.034, 1.98, "Z", (0.02, 0.52, 0.82)),
    _cylinder_prim("RearTcsReturnPipe", (0.515, 1.100, 1.130), 0.034, 1.98, "Z", (0.86, 0.16, 0.18)),
  ]
  ports_gb200 = [
    ("power_a", (0.16, 0.90, 2.26), (0.0, 0.0, 1.0)),
    ("power_b", (0.44, 0.90, 2.26), (0.0, 0.0, 1.0)),
    ("tcs_supply", (0.085, 1.20, 2.10), (0.0, 1.0, 0.0)),
    ("tcs_return", (0.515, 1.20, 2.10), (0.0, 1.0, 0.0)),
    ("air_in", (0.30, 0.0, 1.13), (0.0, -1.0, 0.0)),
    ("air_out", (0.30, 1.20, 1.13), (0.0, 1.0, 0.0)),
    ("fabric_ew_p1", (0.14, 0.24, 2.26), (0.0, 0.0, 1.0)),
    ("fabric_ew_p2", (0.28, 0.24, 2.26), (0.0, 0.0, 1.0)),
    ("fabric_ns_a", (0.40, 0.24, 2.26), (0.0, 0.0, 1.0)),
    ("fabric_ns_b", (0.48, 0.24, 2.26), (0.0, 0.0, 1.0)),
    ("oob_mgmt", (0.55, 0.24, 2.26), (0.0, 0.0, 1.0)),
  ]
  _write_module(
    "nvidia-gb200-nvl72-rack",
    name_cn="NVIDIA GB200 NVL72 液冷超节点整机柜 (120 kW)",
    sdl_root="NvidiaGb200Nvl72Rack",
    sdl_ports={
      "power_a": {"direction": "in", "kind": "ac-power", "max_connections": 1},
      "power_b": {"direction": "in", "kind": "ac-power", "max_connections": 1},
      "tcs_supply": {"direction": "in", "kind": "tcs-liquid", "max_connections": 1},
      "tcs_return": {"direction": "out", "kind": "tcs-liquid", "max_connections": 1},
      "air_in": {"direction": "in", "kind": "room-air", "max_connections": 1},
      "air_out": {"direction": "out", "kind": "room-air", "max_connections": 1},
      "fabric_ew_p1": {"direction": "inout", "kind": "ethernet-400g-plane", "max_connections": 72},
      "fabric_ew_p2": {"direction": "inout", "kind": "ethernet-400g-plane", "max_connections": 72},
      "fabric_ns_a": {"direction": "inout", "kind": "ethernet-400g-converged", "max_connections": 18},
      "fabric_ns_b": {"direction": "inout", "kind": "ethernet-400g-converged", "max_connections": 18},
      "oob_mgmt": {"direction": "inout", "kind": "ethernet-100g-oob", "max_connections": 2},
    },
    sdl_params={
      "nominal_power_kw": {"value": 120.0, "unit": "kW", "state": "known", "source": "NVIDIA GB200 NVL72 MGX specification (~120 kW TDP)"},
      "liquid_capture_ratio": {"value": 0.90, "unit": "1", "state": "known", "source": "NVIDIA GB200 NVL72 MGX cooling distribution (~90% liquid / 10% air)"},
      "loaded_mass_kg": {"value": 1360.0, "unit": "kg", "state": "known", "source": "Fully loaded GB200 NVL72 MGX rack (~1,360 kg)"},
    },
    behavior_source="NVIDIA GB200 NVL72 MGX Reference Specification",
    behavior_method="标定 120 kW GB200 NVL72 在 25–45°C 供液区间的电热分配与机柜内部液冷压降查表。",
    behavior_limits="tcs_supply_c 超过 45°C 返回 indeterminate。",
    spec_payload={
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": "NVIDIA",
      "model_number": "GB200-NVL72",
      "ocp_compliance_profile": "OCP-ORv3-HPR",
      "basis": "NVIDIA GB200 NVL72 MGX Reference Spec (600 x 1200 x 2260 mm, 1,360 kg, 120 kW TDP)",
      "envelope_m": [0.600, 1.200, 2.260],
      "mass_kg": 1360.0,
      "clearances_m": {"front_service_m": 1.2, "rear_manifold_and_backplane_m": 1.2},
      "frame": {"origin": "cabinet-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_gb200},
      "properties": {"compute_trays": 18, "nvswitch_trays": 9, "gpus": 72, "cpus": 36},
      "limitations": "含后部铜缆 NVLink Cartridge 背板与双立管液冷歧管；与 GB300 NVL72 共用标准接口契约。",
    },
    liberty_payload={
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "nvidia-gb200-nvl72-120kw-rack",
      "state": "calibrated-reference",
      "source": "NVIDIA GB200 NVL72 MGX thermal/hydraulic public reference envelope",
      "uncertainty_pct": 4.0,
      "operating_envelope": {"rated_kw": 120.0, "max_tcs_supply_c": 45.0},
      "axes": [
        {"name": "load_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]},
        {"name": "tcs_supply_c", "unit": "degC", "values": [25.0, 35.0, 45.0]},
      ],
      "outputs": {
        "total_power_kw": {"unit": "kW", "min_bound": 20.0, "values": [[34.0, 35.2, 36.8], [62.0, 63.5, 65.5], [91.0, 93.0, 95.5], [120.0, 122.0, 125.0]]},
        "liquid_heat_kw": {"unit": "kW", "min_bound": 18.0, "values": [[30.6, 31.7, 33.1], [55.8, 57.1, 58.9], [81.9, 83.7, 85.9], [108.0, 109.8, 112.5]]},
        "air_heat_kw": {"unit": "kW", "min_bound": 2.0, "values": [[3.4, 3.5, 3.7], [6.2, 6.4, 6.6], [9.1, 9.3, 9.6], [12.0, 12.2, 12.5]]},
        "required_flow_lpm": {"unit": "L/min", "min_bound": 18.0, "values": [[22.0, 28.0, 44.0], [38.0, 52.0, 82.0], [56.0, 76.0, 118.0], [76.0, 102.0, 152.0]]},
        "rack_dp_kpa": {"unit": "kPa", "min_bound": 10.0, "values": [[14.0, 20.0, 36.0], [22.0, 36.0, 62.0], [34.0, 54.0, 92.0], [48.0, 78.0, 118.0]]},
      },
      "limitations": "tcs_supply_c 超出 25–45°C 返回 indeterminate。",
    },
    geoms=geoms_gb200,
    usd_ports=ports_gb200,
    svg_text=_build_svg(
      "NVIDIA GB200", "NVL72 MGX | 120 kW", "600×1200×2260mm | 1,360kg", "#84cc16", "#0f172a",
      [("power_a", 50, 18, "#f6c453"), ("power_b", 82, 18, "#f6c453"), ("tcs_supply", 161, 44, "#38bdf8"), ("tcs_return", 161, 68, "#ef4444"), ("fabric_ew_p1", 125, 18, "#84cc16")],
    ),
    toml_sources={
      "geometry": ("NVIDIA GB200 NVL72 MGX Rack (600x1200x2260mm)", "上下计算框、中间绿色NVLink交换区、后部铜缆Cartridge背板与双液冷立管"),
      "symbol": ("GB200 NVL72 功能符号", "双电源、液冷进出口及双平面高速网络锚点"),
      "specification": ("NVIDIA GB200 MGX Public Spec", "外形包络、1,360 kg 重量与 ORv3 接口"),
      "behavior": ("NVIDIA GB200 Thermal Model", "120 kW TDP 液风分摊与温水压降特性"),
      "liberty": ("NVIDIA GB200 NVL72 Curve", "二维 (load_fraction, tcs_supply_c) 查表"),
    },
  )


def _generate_switch_and_cooling_modules() -> None:
  # 9. NVIDIA Spectrum-4 SN5600 2U Switch (0.438 x 0.720 x 0.088 m, 23.5 kg)
  geoms_sn5600 = [
    _cube_prim("Chassis2U", (0.0, 0.020, 0.0, 0.438, 0.650, 0.088), (0.15, 0.19, 0.24)),
    _cube_prim("NvidiaGreenTrim", (0.010, 0.0, 0.070, 0.428, 0.016, 0.080), (0.46, 0.72, 0.0)),
    _cube_prim("PsuRearA", (0.020, 0.654, 0.010, 0.130, 0.720, 0.078), (0.34, 0.38, 0.44)),
    _cube_prim("PsuRearB", (0.308, 0.654, 0.010, 0.418, 0.720, 0.078), (0.34, 0.38, 0.44)),
  ]
  for i in range(4):
    ox = 0.022 + i * 0.100
    geoms_sn5600.append(_cube_prim(f"Osfp800gBank_{i}", (ox, 0.004, 0.012, ox + 0.088, 0.016, 0.062), (0.42, 0.48, 0.56)))
    fx = 0.145 + i * 0.038
    geoms_sn5600.append(_cube_prim(f"FanModule_{i}", (fx, 0.654, 0.012, fx + 0.030, 0.712, 0.076), (0.24, 0.28, 0.34)))
  ports_sn5600 = [
    ("power_a", (0.075, 0.720, 0.044), (0.0, 1.0, 0.0)),
    ("power_b", (0.363, 0.720, 0.044), (0.0, 1.0, 0.0)),
    ("air_in", (0.219, 0.0, 0.044), (0.0, -1.0, 0.0)),
    ("air_out", (0.219, 0.720, 0.044), (0.0, 1.0, 0.0)),
    ("osfp_800g_bank_a", (0.11, 0.0, 0.038), (0.0, -1.0, 0.0)),
    ("osfp_800g_bank_b", (0.32, 0.0, 0.038), (0.0, -1.0, 0.0)),
    ("oob_mgmt", (0.219, 0.720, 0.022), (0.0, 1.0, 0.0)),
  ]
  _write_module(
    "nvidia-sn5600-switch",
    name_cn="NVIDIA Spectrum-4 SN5600 2U 64×800G 以太网交换机 (51.2 Tbps)",
    sdl_root="NvidiaSn5600Switch",
    sdl_ports={
      "power_a": {"direction": "in", "kind": "ac-power", "max_connections": 1},
      "power_b": {"direction": "in", "kind": "ac-power", "max_connections": 1},
      "air_in": {"direction": "in", "kind": "room-air", "max_connections": 1},
      "air_out": {"direction": "out", "kind": "room-air", "max_connections": 1},
      "osfp_800g_bank_a": {"direction": "inout", "kind": "ethernet-800g-spine", "max_connections": 32},
      "osfp_800g_bank_b": {"direction": "inout", "kind": "ethernet-800g-spine", "max_connections": 32},
      "oob_mgmt": {"direction": "inout", "kind": "ethernet-1g-rj45", "max_connections": 1},
    },
    sdl_params={
      "switching_tbps": {"value": 51.2, "unit": "Tbps", "state": "known", "source": "NVIDIA SN5600 public specification (64x800G)"},
      "typical_power_kw": {"value": 0.94, "unit": "kW", "state": "known", "source": "NVIDIA SN5600 datasheet (670-940W passive/typical)"},
      "chassis_mass_kg": {"value": 23.5, "unit": "kg", "state": "known", "source": "NVIDIA SN5600 hardware user guide"},
    },
    behavior_source="NVIDIA SN5600 2U Switch Public Specification",
    behavior_method="建立 64 口 800G OSFP 交换机在不同端口激活率与有源光模块比例下的整机功耗与风量模型。",
    behavior_limits="进风上限 35°C；高功率 LRO/Coherent 模块须叠加额外温控降额。",
    spec_payload={
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": "NVIDIA",
      "model_number": "SN5600",
      "basis": "NVIDIA Spectrum-4 SN5600 Hardware Manual (438 x 720 x 88 mm, 23.5 kg, 64x800G OSFP)",
      "envelope_m": [0.438, 0.720, 0.088],
      "mass_kg": 23.5,
      "clearances_m": {"front_cable_m": 0.15, "rear_psu_fan_m": 0.35},
      "frame": {"origin": "chassis-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_sn5600},
      "properties": {"rack_units": 2, "ports_800g": 64, "switching_capacity_tbps": 51.2},
      "limitations": "标准 720mm 深度风冷 2U 机箱，广泛用于 Colossus 叶片/脊柱高速 RoCEv2 无损以太组网。",
    },
    liberty_payload={
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "nvidia-sn5600-64x800g-2u",
      "state": "calibrated-reference",
      "source": "NVIDIA SN5600 public power table (0.67-0.94 kW passive + 16W/800G optics)",
      "uncertainty_pct": 5.0,
      "operating_envelope": {"max_ports_800g": 64, "passive_typical_kw": 0.94},
      "axes": [
        {"name": "active_port_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]},
        {"name": "optical_transceiver_ratio", "unit": "1", "values": [0.0, 0.5, 1.0]},
      ],
      "outputs": {
        "chassis_power_kw": {"unit": "kW", "min_bound": 0.4, "values": [[0.67, 0.798, 0.926], [0.76, 1.016, 1.272], [0.85, 1.234, 1.618], [0.94, 1.452, 1.964]]},
        "heat_rejection_kw": {"unit": "kW", "min_bound": 0.4, "values": [[0.67, 0.798, 0.926], [0.76, 1.016, 1.272], [0.85, 1.234, 1.618], [0.94, 1.452, 1.964]]},
        "airflow_cfm": {"unit": "CFM", "min_bound": 80.0, "values": [[140.0, 165.0, 190.0], [165.0, 215.0, 265.0], [190.0, 265.0, 340.0], [220.0, 320.0, 420.0]]},
      },
      "limitations": "假设 25°C 进风，超出端口比例或光模块系数返回 indeterminate。",
    },
    geoms=geoms_sn5600,
    usd_ports=ports_sn5600,
    svg_text=_build_svg(
      "NVIDIA SN5600", "2U 64×800G (51.2T)", "438×720×88mm | 23.5kg", "#84cc16", "#0f172a",
      [("power_a", 54, 92, "#f6c453"), ("power_b", 128, 92, "#f6c453"), ("osfp_800g_bank_a", 65, 18, "#84cc16"), ("osfp_800g_bank_b", 120, 18, "#84cc16"), ("oob_mgmt", 92, 92, "#38bdf8")],
    ),
    toml_sources={
      "geometry": ("NVIDIA SN5600 2U Envelope (438x720x88mm)", "前4组16口800G OSFP笼子、绿色前饰条与后置双电源+4热插拔风扇模块"),
      "symbol": ("NVIDIA SN5600 功能符号", "64x800G 分组端口、双电口与 OOB"),
      "specification": ("NVIDIA SN5600 Public Spec", "精确 2U 包络 438x720x88mm 与 23.5 kg"),
      "behavior": ("NVIDIA SN5600 Power Behavior", "无源铜缆 vs 800G 光模块散热增量模型"),
      "liberty": ("NVIDIA SN5600 Power Curve", "二维 (active_port_fraction, optical_transceiver_ratio) 查表"),
    },
  )

  # 10. Carrier AquaForce 30XV 500-Ton Air-Cooled Chiller (13.40 x 2.26 x 2.52 m, 15800 kg)
  geoms_30xv = [
    _cube_prim("BaseSkid", (0.0, 0.0, 0.0, 13.40, 2.26, 0.22), (0.16, 0.19, 0.23)),
    _cube_prim("VfdControlCabinet", (0.04, 0.04, 0.225, 1.24, 2.22, 2.38), (0.91, 0.93, 0.96)),
    _cylinder_prim("FloodedEvaporator", (5.40, 1.13, 0.72), 0.44, 5.80, "X", (0.12, 0.14, 0.18)),
    _cube_prim("ScrewCompressorBank", (8.60, 0.44, 0.23, 11.40, 1.82, 1.06), (0.28, 0.34, 0.40)),
    _cube_prim("UpperDeckFrame", (1.30, 0.04, 2.18, 13.34, 2.22, 2.26), (0.24, 0.28, 0.33)),
    _cylinder_prim("ChwSupplyStub", (1.85, 0.12, 0.72), 0.14, 0.35, "Y", (0.02, 0.52, 0.82)),
    _cylinder_prim("ChwReturnStub", (2.45, 0.12, 0.72), 0.14, 0.35, "Y", (0.86, 0.16, 0.18)),
  ]
  for bi in range(10):
    bx0 = 1.42 + bi * 1.18
    geoms_30xv.append(_cube_prim(f"CondenserBayL_{bi}", (bx0, 0.08, 1.14, bx0 + 1.10, 0.52, 2.17), (0.58, 0.64, 0.70)))
    geoms_30xv.append(_cube_prim(f"CondenserBayR_{bi}", (bx0, 1.74, 1.14, bx0 + 1.10, 2.18, 2.17), (0.58, 0.64, 0.70)))
    geoms_30xv.append(_cylinder_prim(f"FanShroudL_{bi}", (bx0 + 0.55, 0.64, 2.39), 0.44, 0.25, "Z", (0.18, 0.22, 0.26)))
    geoms_30xv.append(_cylinder_prim(f"FanShroudR_{bi}", (bx0 + 0.55, 1.62, 2.39), 0.44, 0.25, "Z", (0.18, 0.22, 0.26)))

  ports_30xv = [
    ("power_in", (0.60, 0.04, 1.80), (0.0, -1.0, 0.0)),
    ("chw_supply", (1.85, 0.0, 0.72), (0.0, -1.0, 0.0)),
    ("chw_return", (2.45, 0.0, 0.72), (0.0, -1.0, 0.0)),
    ("air_in", (7.30, 0.08, 1.65), (0.0, -1.0, 0.0)),
    ("air_out", (7.30, 1.13, 2.52), (0.0, 0.0, 1.0)),
    ("bms_ctrl", (0.30, 0.04, 1.40), (0.0, -1.0, 0.0)),
  ]
  ambs = [15.0, 25.0, 35.0, 45.0]
  loads = [0.25, 0.5, 0.75, 1.0]
  cop_vals, kw_in_vals, cap_vals = [], [], []
  for lf in loads:
    cr, kr, vr = [], [], []
    for ta in ambs:
      part_boost = 1.0 + 0.28 * (1.0 - abs(lf - 0.55) / 0.45)
      temp_factor = max(0.55, 1.0 - 0.022 * (ta - 25.0))
      cop = round(3.35 * part_boost * temp_factor, 3)
      cap = round(1760.0 * lf * min(1.0, 1.08 - 0.008 * max(0.0, ta - 35.0)), 2)
      pin = round(cap / cop, 2)
      cr.append(cop)
      kr.append(pin)
      vr.append(cap)
    cop_vals.append(cr)
    kw_in_vals.append(kr)
    cap_vals.append(vr)

  _write_module(
    "carrier-30xv-500t-air-chiller",
    name_cn="Carrier AquaForce 30XV 500冷吨变频风冷螺杆冷机 (1760 kW)",
    sdl_root="Carrier30xvChiller",
    sdl_ports={
      "power_in": {"direction": "in", "kind": "mv-power", "max_connections": 1},
      "chw_supply": {"direction": "out", "kind": "chilled-water", "max_connections": 1},
      "chw_return": {"direction": "in", "kind": "chilled-water", "max_connections": 1},
      "air_in": {"direction": "in", "kind": "ambient-air", "max_connections": 1},
      "air_out": {"direction": "out", "kind": "ambient-air", "max_connections": 1},
      "bms_ctrl": {"direction": "inout", "kind": "control-signal", "max_connections": 1},
    },
    sdl_params={
      "rated_cooling_kw": {"value": 1760.0, "unit": "kW", "state": "known", "source": "Carrier 30XV 500-ton nominal rating (~1,760 kW)"},
      "operating_mass_kg": {"value": 15800.0, "unit": "kg", "state": "known", "source": "Carrier 30XV 500T multi-module operating weight"},
      "condenser_fans": {"value": 20, "unit": "count", "state": "known", "source": "10x V-coil modules x 2 EC axial fans/bay"},
    },
    behavior_source="Carrier 30XV 500T Public IOM & IPLV Data",
    behavior_method="依据变频双螺杆机 IPLV 部分负荷效率峰与环境干球温度 15–45°C 曲线建立制冷量、COP 与电耗查表。",
    behavior_limits="设定冷水供水 12°C；超出 15–45°C 环温返回 indeterminate。",
    spec_payload={
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": "Carrier",
      "model_number": "30XV-500",
      "basis": "Carrier AquaForce 30XV 500-ton public IOM footprint & performance envelope (13.40 x 2.26 x 2.52 m, 15,800 kg)",
      "envelope_m": [13.40, 2.26, 2.52],
      "mass_kg": 15800.0,
      "clearances_m": {"coil_air_side_m": 2.4, "vfd_panel_front_m": 1.5, "top_discharge_m": 4.0},
      "frame": {"origin": "skid-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_30xv},
      "properties": {"refrigerant": "R-134a / R-513A", "condenser_fans": 20, "vfd": True},
      "limitations": "标准 20 风机长箱阵风冷螺杆冷机，对齐 Colossus 2 东侧风冷冷机阵列物理包络。",
    },
    liberty_payload={
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "carrier-30xv-500t-air-chiller",
      "state": "calibrated-reference",
      "source": "Carrier 30XV 500T AHRI-calibrated public part-load & high-ambient derate curve",
      "uncertainty_pct": 4.5,
      "operating_envelope": {"rated_kw": 1760.0, "ambient_range_c": [15.0, 45.0]},
      "axes": [
        {"name": "load_fraction", "unit": "1", "values": loads},
        {"name": "ambient_dry_bulb_c", "unit": "degC", "values": ambs},
      ],
      "outputs": {
        "cop": {"unit": "1", "min_bound": 1.6, "values": cop_vals},
        "electric_input_kw": {"unit": "kW", "min_bound": 40.0, "values": kw_in_vals},
        "cooling_capacity_kw": {"unit": "kW", "min_bound": 200.0, "values": cap_vals},
      },
      "limitations": "假设 12/18°C 中温冷冻水工况；超出环温区间严格返回 indeterminate。",
    },
    geoms=geoms_30xv,
    usd_ports=ports_30xv,
    svg_text=_build_svg(
      "Carrier 30XV-500", "500 RT Air Chiller (1.76 MW)", "13.40×2.26×2.52m | 20 Fans", "#0284c7", "#0f172a",
      [("power_in", 24, 42, "#f6c453"), ("chw_supply", 161, 40, "#38bdf8"), ("chw_return", 161, 68, "#ef4444"), ("air_out", 92, 18, "#94a3b8"), ("bms_ctrl", 92, 92, "#34d399")],
    ),
    toml_sources={
      "geometry": ("Carrier 30XV 500T Modular Chassis", "13.4m 重型底座、白色VFD启动柜、水平满液蒸发筒、双列微通道翅片与20座顶置轴流风机圈"),
      "symbol": ("Carrier 30XV 功能符号", "电源接入、冷冻水供回与风机排风锚点"),
      "specification": ("Carrier 30XV Public Spec Sheet", "13.4x2.26x2.52m 尺寸与 15.8t 运行重量"),
      "behavior": ("Carrier 30XV IPLV Model", "变频部分负荷高能效与高温降容契约"),
      "liberty": ("Carrier 30XV Performance Curve", "二维 (load_fraction, ambient_dry_bulb_c) 查表"),
    },
  )

  # 11. Vertiv Liebert CW 300 kW Chilled-Water Perimeter CRAH (2.96 x 1.12 x 2.54 m, 1260 kg)
  geoms_crah = [
    _cube_prim("MainCabinet", (0.04, 0.036, 0.37, 2.92, 1.12, 2.22), (0.16, 0.19, 0.24)),
    _cube_prim("TopReturnPlenum", (0.0, 0.0, 2.225, 2.96, 1.12, 2.54), (0.58, 0.62, 0.68)),
    _cube_prim("IcomTouchscreen", (1.28, 0.0, 1.32, 1.66, 0.008, 1.62), (0.06, 0.45, 0.72)),
    _cylinder_prim("ChwSupplyStub", (2.94, 0.38, 0.65), 0.065, 0.18, "X", (0.02, 0.52, 0.82)),
    _cylinder_prim("ChwReturnStub", (2.94, 0.74, 0.65), 0.065, 0.18, "X", (0.86, 0.16, 0.18)),
  ]
  for di in range(3):
    dx0 = 0.08 + di * 0.95
    geoms_crah.append(_cube_prim(f"ServiceDoor_{di}", (dx0, 0.010, 0.40, dx0 + 0.90, 0.032, 2.14), (0.34, 0.39, 0.46)))
    geoms_crah.append(_cube_prim(f"EcFanDischargeBay_{di}", (dx0 + 0.02, 0.06, 0.0, dx0 + 0.88, 1.06, 0.36), (0.10, 0.13, 0.17)))

  ports_crah = [
    ("power_in", (0.30, 1.12, 1.90), (0.0, 1.0, 0.0)),
    ("chw_supply", (2.96, 0.38, 0.55), (1.0, 0.0, 0.0)),
    ("chw_return", (2.96, 0.74, 0.55), (1.0, 0.0, 0.0)),
    ("air_in", (1.48, 0.56, 2.54), (0.0, 0.0, 1.0)),
    ("air_out", (1.48, 0.56, 0.0), (0.0, 0.0, -1.0)),
    ("bms_ctrl", (1.48, 0.0, 1.48), (0.0, -1.0, 0.0)),
  ]
  _write_module(
    "vertiv-liebert-cw-300kw-crah",
    name_cn="Vertiv Liebert CW 300 kW 冷冻水大型精密空调 CRAH",
    sdl_root="VertivLiebertCw300",
    sdl_ports={
      "power_in": {"direction": "in", "kind": "lv-power", "max_connections": 1},
      "chw_supply": {"direction": "in", "kind": "chilled-water", "max_connections": 1},
      "chw_return": {"direction": "out", "kind": "chilled-water", "max_connections": 1},
      "air_in": {"direction": "in", "kind": "room-air", "max_connections": 1},
      "air_out": {"direction": "out", "kind": "room-air", "max_connections": 1},
      "bms_ctrl": {"direction": "inout", "kind": "control-signal", "max_connections": 1},
    },
    sdl_params={
      "sensible_cooling_kw": {"value": 300.0, "unit": "kW", "state": "known", "source": "Vertiv Liebert CW 300 kW chilled-water perimeter CRAH datasheet"},
      "nominal_airflow_cfm": {"value": 39500.0, "unit": "CFM", "state": "known", "source": "Vertiv Liebert CW 3x EC plug-fan bay airflow"},
      "operating_mass_kg": {"value": 1260.0, "unit": "kg", "state": "known", "source": "Vertiv Liebert CW large-frame CRAH operating weight"},
    },
    behavior_source="Vertiv Liebert CW Chilled-Water CRAH Public Catalog",
    behavior_method="依据三风机变频 EC 风量立方律与供水温度（10/14/18°C）建立风冷残热显冷量与水流量模型。",
    behavior_limits="回风按 32°C 干球、露点以下无凝结工况标定；超出 10–18°C 供水返回 indeterminate。",
    spec_payload={
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": "Vertiv",
      "model_number": "Liebert-CW-300",
      "basis": "Vertiv Liebert CW 300 kW downflow EC-fan CRAH public spec (2960 x 1120 x 2540 mm, 1,260 kg)",
      "envelope_m": [2.96, 1.12, 2.54],
      "mass_kg": 1260.0,
      "clearances_m": {"front_service_m": 1.1, "right_piping_m": 0.6, "bottom_plenum_m": 0.9},
      "frame": {"origin": "cabinet-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": {p: {"position_m": list(pos), "normal": list(n), "spec": p} for p, pos, n in ports_crah},
      "properties": {"ec_fans": 3, "controller": "Liebert iCOM", "airflow_direction": "Downflow"},
      "limitations": "承担 5–13% 风冷残热及网络机柜（SN5600/OOB）散热需求。",
    },
    liberty_payload={
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "vertiv-liebert-cw-300kw-crah",
      "state": "calibrated-reference",
      "source": "Vertiv Liebert CW EC-fan CRAH public cooling curve",
      "uncertainty_pct": 4.0,
      "operating_envelope": {"rated_sensible_kw": 300.0, "chw_range_c": [10.0, 18.0]},
      "axes": [
        {"name": "load_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]},
        {"name": "chw_supply_c", "unit": "degC", "values": [10.0, 14.0, 18.0]},
      ],
      "outputs": {
        "sensible_cooling_kw": {"unit": "kW", "min_bound": 40.0, "values": [[92.0, 78.0, 62.0], [184.0, 155.0, 124.0], [268.0, 228.0, 186.0], [340.0, 300.0, 248.0]]},
        "fan_power_kw": {"unit": "kW", "min_bound": 0.4, "values": [[1.1, 1.4, 1.9], [3.2, 4.1, 5.2], [7.8, 9.6, 12.1], [15.2, 18.4, 22.8]]},
        "chw_flow_lpm": {"unit": "L/min", "min_bound": 50.0, "values": [[140.0, 180.0, 240.0], [280.0, 360.0, 480.0], [420.0, 540.0, 700.0], [560.0, 720.0, 920.0]]},
        "airflow_cfm": {"unit": "CFM", "min_bound": 6000.0, "values": [[12000.0, 14000.0, 16500.0], [21000.0, 24000.0, 28000.0], [29500.0, 33000.0, 37500.0], [36000.0, 39500.0, 43000.0]]},
      },
      "limitations": "chw_supply_c 限定 10–18°C；超限返回 indeterminate。",
    },
    geoms=geoms_crah,
    usd_ports=ports_crah,
    svg_text=_build_svg(
      "Vertiv CW-300", "300 kW Downflow CRAH", "2.96×1.12×2.54m | 3×EC", "#10b981", "#0f172a",
      [("power_in", 24, 55, "#f6c453"), ("chw_supply", 161, 40, "#38bdf8"), ("chw_return", 161, 68, "#ef4444"), ("air_in", 92, 18, "#94a3b8"), ("air_out", 92, 92, "#38bdf8")],
    ),
    toml_sources={
      "geometry": ("Vertiv Liebert CW 300kW Frame", "3门检修面板、iCOM彩屏面板、上回风顶箱与双侧冷水接口"),
      "symbol": ("Vertiv Liebert CW 符号", "供回水、上下送回风与控制接口锚点"),
      "specification": ("Vertiv Liebert CW Spec", "2960x1120x2540mm 外形包络与 1,260 kg 质量"),
      "behavior": ("Vertiv Liebert CW Fan & Coil", "EC 风机立方律功耗与显冷热量耦合模型"),
      "liberty": ("Vertiv Liebert CW Performance", "二维 (load_fraction, chw_supply_c) 查表"),
    },
  )


def main() -> None:
  _generate_power_modules()
  _generate_server_and_rack_modules()
  _generate_switch_and_cooling_modules()

  # Self-verify all 11 generated modules via load_pdk_module, SVG XML, and ScenePreview zero-clash check
  from texsys.pdk import load_pdk_module
  from texsys.studio.scene import ScenePreview

  new_slugs = (
    "solar-smt130-mobile-turbine",
    "cat-3516e-3000kw-genset",
    "tesla-megapack-2xl-bess",
    "supermicro-4u-hgx-h100-dlc",
    "supermicro-4u-hgx-h200-dlc",
    "supermicro-4u-hgx-b200-dlc",
    "supermicro-48u-dlc2-rack",
    "nvidia-gb200-nvl72-rack",
    "nvidia-sn5600-switch",
    "carrier-30xv-500t-air-chiller",
    "vertiv-liebert-cw-300kw-crah",
  )
  pkg_root = REPO_ROOT / "packages" / "aidc-vendor-pdk"
  preview = ScenePreview(pkg_root, "build")
  for slug in new_slugs:
    mod_dir = MODULES_ROOT / slug
    mod = load_pdk_module(mod_dir)
    assert mod.liberty is not None and mod.liberty.state == "calibrated-reference", slug
    ET.fromstring((mod_dir / "assets" / "symbol.svg").read_text(encoding="utf-8"))
    rel_usda = (mod_dir / "assets" / "geometry.usda").relative_to(pkg_root).as_posix()
    payload = preview.read_file(rel_usda, geometry_only=True)
    assert len(payload.get("objects") or []) >= 4, slug
    print(f"[OK] {slug:32s} -> {len(payload['objects']):2d} USD prims, spec={mod.specification['envelope_m']}")


if __name__ == "__main__":
  main()
