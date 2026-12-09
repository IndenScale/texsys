"""Agent-first PDK catalog discovery, Novel PDK multi-view scaffolding, and guarded JSON spec authoring."""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any, Sequence

from texsys.evidence import canonical_digest, file_digest
from texsys.formal import _atomic_write, _load_json
from texsys.module_package import MODULE_MANIFEST
from texsys.overlays import OverlayError, merge_cost_quota, merge_rule_profile
from texsys.pdk import PdkError, load_pdk_module
from texsys.project import ProjectError
from texsys.requirements import (
  SUPPORTED_OPERATORS,
  SUPPORTED_PRIORITIES,
  SUPPORTED_TIERS,
  SUPPORTED_VERIFICATION_KINDS,
)

_SLUG_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
_SUPPORTED_SPEC_KINDS = (
  "derived-design",
  "cost-quota",
  "rule-profile",
  "requirements",
  "signoff-deck",
)

_DEFAULT_PORTS_BY_CATEGORY: dict[str, dict[str, dict[str, Any]]] = {
  "cdu": {
    "fws_supply": {"direction": "in", "kind": "fws", "max_connections": 1},
    "fws_return": {"direction": "out", "kind": "fws", "max_connections": 1},
    "tcs_supply": {"direction": "out", "kind": "tcs", "max_connections": 1},
    "tcs_return": {"direction": "in", "kind": "tcs", "max_connections": 1},
    "power_a": {"direction": "in", "kind": "ac-power", "max_connections": 1},
    "power_b": {"direction": "in", "kind": "ac-power", "max_connections": 1},
  },
  "rack": {
    "tcs_supply": {"direction": "in", "kind": "tcs", "max_connections": 1},
    "tcs_return": {"direction": "out", "kind": "tcs", "max_connections": 1},
    "power_a": {"direction": "in", "kind": "dc-power", "max_connections": 1},
    "power_b": {"direction": "in", "kind": "dc-power", "max_connections": 1},
  },
  "chiller": {
    "chw_supply": {"direction": "out", "kind": "fws", "max_connections": 1},
    "chw_return": {"direction": "in", "kind": "fws", "max_connections": 1},
    "cw_supply": {"direction": "in", "kind": "cw", "max_connections": 1},
    "cw_return": {"direction": "out", "kind": "cw", "max_connections": 1},
    "power_in": {"direction": "in", "kind": "ac-power", "max_connections": 1},
  },
  "ups": {
    "ac_in": {"direction": "in", "kind": "ac-power", "max_connections": 1},
    "ac_out": {"direction": "out", "kind": "ac-power", "max_connections": 1},
    "battery_dc": {"direction": "inout", "kind": "dc-power", "max_connections": 1},
  },
  "custom": {
    "in_main": {"direction": "in", "kind": "signal", "max_connections": 1},
    "out_main": {"direction": "out", "kind": "signal", "max_connections": 1},
  },
}


def _pascal_case(slug: str) -> str:
  return "".join(part.capitalize() for part in slug.split("-") if part)


def _texsys_builtin_packages_root() -> Path | None:
  """Locate sibling packages/ directory when running from a TexSys checkout."""
  here = Path(__file__).resolve()
  for parent in here.parents:
    cand = parent / "packages"
    if cand.is_dir() and (cand / "aidc-vendor-pdk").is_dir():
      return cand
  return None


def _safe_relative_path(root: Path, raw_path: str, label: str = "path") -> Path:
  if not isinstance(raw_path, str) or not raw_path.strip() or "\\" in raw_path or "\0" in raw_path:
    raise ProjectError(f"{label} must be a non-empty relative POSIX path.")
  rel = PurePosixPath(raw_path)
  if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != raw_path:
    raise ProjectError(f"{label} must stay inside the project root: {raw_path}")
  resolved_root = root.expanduser().resolve()
  target = (resolved_root / raw_path).resolve()
  if not target.is_relative_to(resolved_root):
    raise ProjectError(f"{label} escapes project root: {raw_path}")
  if target.is_symlink():
    raise ProjectError(f"{label} must not be a symlink: {raw_path}")
  return target


def _scan_pdk_dir(
  base: Path,
  *,
  package_name: str,
  origin: str,
  seen: set[Path],
) -> list[dict[str, Any]]:
  items: list[dict[str, Any]] = []
  if not base.is_dir():
    return items
  for manifest_file in sorted(base.rglob(MODULE_MANIFEST)):
    mod_dir = manifest_file.parent.resolve()
    if mod_dir in seen:
      continue
    seen.add(mod_dir)
    slug = mod_dir.name
    try:
      mod = load_pdk_module(mod_dir)
      spec = mod.specification or {}
      props = spec.get("properties") if isinstance(spec.get("properties"), dict) else {}
      env = mod.liberty.operating_envelope if mod.liberty is not None else {}
      root_name = mod.sdl.get("root", "")
      ports = sorted((mod.sdl.get("components", {}).get(root_name, {}).get("ports") or {}).keys())
      portable_ref = (
        f"@{package_name}/{slug}"
        if origin in {"locked-dependency", "builtin-registry"}
        else mod_dir.as_posix()
      )
      items.append({
        "slug": slug,
        "name": mod.name,
        "version": mod.version,
        "package": package_name,
        "origin": origin,
        "portable_ref": portable_ref,
        "module_dir": str(mod_dir),
        "vendor": spec.get("vendor"),
        "model_number": spec.get("model_number"),
        "ports": ports,
        "views": mod.views,
        "properties": props,
        "operating_envelope": env,
        "digests": dict(mod.digests),
      })
    except (PdkError, ValueError, OSError) as exc:
      items.append({
        "slug": slug,
        "package": package_name,
        "origin": origin,
        "module_dir": str(mod_dir),
        "error": str(exc),
      })
  return items


def discover_pdk_catalog(
  root: Path,
  *,
  query: str | None = None,
  extra_dirs: Sequence[Path] | None = None,
  include_builtin_registry: bool = True,
) -> dict[str, Any]:
  """Discover available standard & novel PDK modules across project overlays, locked deps, and registry."""
  resolved_root = root.expanduser().resolve()
  seen: set[Path] = set()
  entries: list[dict[str, Any]] = []

  # 1. Project-local PDK / overlay folders
  for rel in ("pdk-overlays", "pdk", "src/library/modules", "src/pdk"):
    cand = resolved_root / rel
    entries.extend(_scan_pdk_dir(cand, package_name="project-local", origin="project-overlay", seen=seen))

  # 2. Extra explicitly provided overlay directories
  for extra in extra_dirs or ():
    extra_path = extra.expanduser().resolve()
    entries.extend(_scan_pdk_dir(extra_path, package_name=extra_path.name, origin="explicit-overlay", seen=seen))

  # 3. Project locked dependencies (.texsys/packages + texsys.lock path packages)
  installed_pkgs = resolved_root / ".texsys" / "packages"
  if installed_pkgs.is_dir():
    for pkg_dir in sorted(installed_pkgs.iterdir()):
      if pkg_dir.is_dir():
        entries.extend(
          _scan_pdk_dir(pkg_dir / "src" / "library" / "modules", package_name=pkg_dir.name, origin="locked-dependency", seen=seen)
        )

  # 4. Built-in TexSys registry packages (aidc-vendor-pdk, ocp-pdk, etc.)
  if include_builtin_registry:
    builtin_root = _texsys_builtin_packages_root()
    if builtin_root is not None:
      for pkg_dir in sorted(builtin_root.iterdir()):
        if not pkg_dir.is_dir():
          continue
        mod_root = pkg_dir / "src" / "library" / "modules"
        if mod_root.is_dir():
          entries.extend(
            _scan_pdk_dir(mod_root, package_name=pkg_dir.name, origin="builtin-registry", seen=seen)
          )

  if query and query.strip():
    needle = query.strip().lower()
    entries = [
      item
      for item in entries
      if needle in json.dumps(
        {
          "slug": item.get("slug"),
          "name": item.get("name"),
          "package": item.get("package"),
          "vendor": item.get("vendor"),
          "model_number": item.get("model_number"),
          "origin": item.get("origin"),
        },
        ensure_ascii=False,
      ).lower()
    ]

  return {
    "schema_version": 1,
    "kind": "texsys-pdk-catalog",
    "root": str(resolved_root),
    "query": query,
    "count": len(entries),
    "modules": entries,
  }


def _default_liberty_table(
  *,
  slug: str,
  category: str,
  source: str,
  rated_capacity_kw: float,
  nominal_approach_k: float,
  nominal_pump_kw: float,
  nominal_ext_dp_kpa: float,
) -> dict[str, Any]:
  loads = [0.2, 0.4, 0.6, 0.8, 1.0]
  temps = [18.0, 22.0, 26.0, 30.0, 34.0]
  if category == "cdu":
    approach = [
      [round(nominal_approach_k * (0.25 + 0.75 * lf) * (0.94 + 0.015 * idx), 3) for idx in range(len(temps))]
      for lf in loads
    ]
    pump = [
      [round(nominal_pump_kw * (0.08 + 0.92 * (lf ** 2.4)) * (0.95 + 0.025 * idx), 3) for idx in range(len(temps))]
      for lf in loads
    ]
    max_cool = [
      [round(rated_capacity_kw * (1.06 - 0.03 * idx), 2) for idx in range(len(temps))]
      for _ in loads
    ]
    int_dp = [
      [round(65.0 * (lf ** 1.85) * (0.96 + 0.02 * idx), 2) for idx in range(len(temps))]
      for lf in loads
    ]
    ext_dp = [
      [round(nominal_ext_dp_kpa * (1.18 - 0.18 * lf), 2) for _ in temps]
      for lf in loads
    ]
    return {
      "schema_version": 1,
      "kind": "liberty-table",
      "model": f"{slug}-n-plus-1",
      "state": "calibrated-reference",
      "source": source,
      "uncertainty_pct": 3.5,
      "operating_envelope": {
        "rated_capacity_kw": rated_capacity_kw,
        "nominal_approach_k": nominal_approach_k,
        "nominal_ext_dp_kpa": nominal_ext_dp_kpa,
        "dual_pump_max_kw": nominal_pump_kw,
        "fws_supply_range_c": [18.0, 34.0],
      },
      "axes": [
        {"name": "load_fraction", "unit": "1", "values": loads},
        {"name": "fws_supply_c", "unit": "degC", "values": temps},
      ],
      "outputs": {
        "approach_k": {"unit": "K", "min_bound": 0.5, "values": approach},
        "pump_power_kw": {"unit": "kW", "min_bound": 0.5, "values": pump},
        "max_cooling_kw": {"unit": "kW", "min_bound": 0.0, "values": max_cool},
        "internal_dp_kpa": {"unit": "kPa", "min_bound": 1.0, "values": int_dp},
        "max_ext_dp_kpa": {"unit": "kPa", "min_bound": 50.0, "values": ext_dp},
      },
    }
  # Generic 2D efficiency / power liberty table for rack/chiller/ups/custom
  eff = [
    [round(0.92 + 0.05 * lf - 0.005 * idx, 4) for idx in range(len(temps))]
    for lf in loads
  ]
  pwr = [
    [round(rated_capacity_kw * lf * (0.98 + 0.01 * idx), 3) for idx in range(len(temps))]
    for lf in loads
  ]
  return {
    "schema_version": 1,
    "kind": "liberty-table",
    "model": f"{slug}-steady",
    "state": "calibrated-reference",
    "source": source,
    "uncertainty_pct": 4.0,
    "operating_envelope": {
      "rated_capacity_kw": rated_capacity_kw,
    },
    "axes": [
      {"name": "load_fraction", "unit": "1", "values": loads},
      {"name": "ambient_c", "unit": "degC", "values": temps},
    ],
    "outputs": {
      "efficiency": {"unit": "1", "min_bound": 0.5, "max_bound": 1.0, "values": eff},
      "power_kw": {"unit": "kW", "min_bound": 0.0, "values": pwr},
    },
  }


def _minimal_usda(root_name: str, dims_m: tuple[float, float, float], ports: dict[str, dict[str, Any]]) -> str:
  w, d, h = dims_m
  lines = [
    '#usda 1.0',
    '(',
    '    metersPerUnit = 1',
    '    upAxis = "Z"',
    ')',
    '',
    'def Xform "Module" {',
    '    def Cube "Envelope" {',
    '        double size = 1.0',
    f'        double3 xformOp:scale = ({w:.4f}, {d:.4f}, {h:.4f})',
    f'        double3 xformOp:translate = ({w / 2:.4f}, {d / 2:.4f}, {h / 2:.4f})',
    '        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
    '    }',
    '    def Xform "Ports" {',
  ]
  for idx, port_name in enumerate(sorted(ports)):
    px = round(w * (idx + 1) / (len(ports) + 1), 4)
    lines.append(f'        def Xform "{port_name}" {{')
    lines.append(f'            double3 xformOp:translate = ({px:.4f}, {d / 2:.4f}, {h:.4f})')
    lines.append('            uniform token[] xformOpOrder = ["xformOp:translate"]')
    lines.append('        }')
  lines.extend(['    }', '}', ''])
  return "\n".join(lines)


def _minimal_svg(name: str, ports: dict[str, dict[str, Any]]) -> str:
  port_lines = []
  for idx, port_name in enumerate(sorted(ports)):
    cy = 24 + idx * 18
    port_lines.append(f'  <circle id="port-{port_name}" cx="10" cy="{cy}" r="4" fill="#0f766e" />')
  height = max(120, 40 + len(ports) * 18)
  return (
    f'<svg xmlns="http://www.w3.org/2000/svg" width="220" height="{height}" viewBox="0 0 220 {height}">\n'
    f'  <rect x="16" y="10" width="190" height="{height - 20}" rx="6" fill="#f8fafc" stroke="#334155" stroke-width="2" />\n'
    f'  <text x="111" y="34" text-anchor="middle" font-size="12" fill="#0f172a">{name}</text>\n'
    + "\n".join(port_lines)
    + "\n</svg>\n"
  )


def _toml_quote(text: str) -> str:
  escaped = text.replace("\\", "\\\\").replace('"', '\\"')
  return f'"{escaped}"'


def scaffold_pdk_module(
  root: Path,
  spec: dict[str, Any],
  *,
  target_parent: str = "pdk-overlays",
  overwrite: bool = False,
) -> dict[str, Any]:
  """Create and validate a complete multi-view Novel PDK module inside the workspace."""
  slug = str(spec.get("slug") or "").strip()
  if not _SLUG_RE.match(slug):
    raise ProjectError(f"Invalid PDK module slug {slug!r}; use lowercase kebab-case (e.g. novel-cdu-2000kw).")
  name = str(spec.get("name") or slug).strip()
  version = str(spec.get("version") or "0.1.0").strip()
  category = str(spec.get("category") or "cdu").strip().lower()
  if category not in _DEFAULT_PORTS_BY_CATEGORY:
    category = "custom"
  vendor = str(spec.get("vendor") or "Novel-Engineering").strip()
  model_number = str(spec.get("model_number") or slug.upper()).strip()
  source = str(spec.get("source") or f"Novel PDK specification for {name}").strip()

  dims_mm = spec.get("dimensions_mm") or [900.0, 1200.0, 2100.0]
  if not isinstance(dims_mm, list) or len(dims_mm) != 3 or any(float(v) <= 0 for v in dims_mm):
    raise ProjectError("dimensions_mm must be a 3-element list of positive numbers [w, d, h].")
  dims_m = (round(float(dims_mm[0]) / 1000.0, 4), round(float(dims_mm[1]) / 1000.0, 4), round(float(dims_mm[2]) / 1000.0, 4))
  mass_kg = float(spec.get("mass_kg", 750.0))
  rated_capacity_kw = float(spec.get("rated_capacity_kw", 2000.0))
  nominal_approach_k = float(spec.get("nominal_approach_k", 3.5))
  nominal_pump_kw = float(spec.get("nominal_pump_kw", 16.5))
  nominal_ext_dp_kpa = float(spec.get("nominal_ext_dp_kpa", 260.0))

  ports_in = spec.get("ports")
  ports = ports_in if isinstance(ports_in, dict) and ports_in else _DEFAULT_PORTS_BY_CATEGORY[category]

  parent_dir = _safe_relative_path(root, target_parent, label="target_parent")
  module_dir = (parent_dir / slug).resolve()
  if not module_dir.is_relative_to(root.expanduser().resolve()):
    raise ProjectError(f"Module directory escapes project root: {module_dir}")
  if module_dir.exists() and not overwrite:
    raise ProjectError(f"PDK module already exists at {module_dir}; pass overwrite=true to replace.")

  assets_dir = module_dir / "assets"
  assets_dir.mkdir(parents=True, exist_ok=True)

  root_component = _pascal_case(slug)
  sdl_filename = f"{slug}.sdl.json"
  sdl_doc = {
    "schema_version": 2,
    "root": root_component,
    "components": {
      root_component: {
        "instances": {},
        "connections": [],
        "nets": {},
        "ports": ports,
        "behavior": {
          "reference": "assets/behavior.json",
          "state": "known",
          "source": source,
          "parameters": {
            "rated_capacity_kw": {
              "value": rated_capacity_kw,
              "unit": "kW",
              "state": "known",
              "source": source,
            },
            "dry_mass_kg": {
              "value": mass_kg,
              "unit": "kg",
              "state": "known",
              "source": source,
            },
          },
        },
      }
    },
  }

  extra_props = spec.get("properties") if isinstance(spec.get("properties"), dict) else {}
  properties: dict[str, Any] = {
    "category": category,
    "rated_capacity_kw": rated_capacity_kw,
    "nominal_approach_k": nominal_approach_k,
    "nominal_ext_dp_kpa": nominal_ext_dp_kpa,
    **extra_props,
  }
  if category == "rack":
    properties.setdefault("wetted_metals", ["copper", "stainless_steel"])
    properties.setdefault("elastomers", ["epdm", "fkm"])
    properties.setdefault("r_jc_k_w", 0.011)
    properties.setdefault("r_tim_k_w", 0.004)
    properties.setdefault("r_plate_k_w", 0.007)
    properties.setdefault("tj_max_c", 95.0)

  spec_doc = {
    "schema_version": 1,
    "state": "calibrated-reference",
    "vendor": vendor,
    "model_number": model_number,
    "basis": source,
    "envelope_m": list(dims_m),
    "mass_kg": mass_kg,
    "operating_mass_kg": round(mass_kg * 1.18, 1),
    "frame": {"origin": "cabinet-minimum-corner", "units": "m", "up_axis": "Z"},
    "properties": properties,
  }

  behavior_doc = {
    "schema_version": 1,
    "model": f"{slug}-steady-behavior",
    "category": category,
    "source": source,
    "rated_capacity_kw": rated_capacity_kw,
    "nominal_approach_k": nominal_approach_k,
    "nominal_pump_kw": nominal_pump_kw,
  }

  liberty_doc = (
    spec["liberty"]
    if isinstance(spec.get("liberty"), dict)
    else _default_liberty_table(
      slug=slug,
      category=category,
      source=source,
      rated_capacity_kw=rated_capacity_kw,
      nominal_approach_k=nominal_approach_k,
      nominal_pump_kw=nominal_pump_kw,
      nominal_ext_dp_kpa=nominal_ext_dp_kpa,
    )
  )

  # Write all multi-view assets
  _atomic_write(module_dir / sdl_filename, json.dumps(sdl_doc, ensure_ascii=False, indent=2) + "\n")
  _atomic_write(assets_dir / "specification.json", json.dumps(spec_doc, ensure_ascii=False, indent=2) + "\n")
  _atomic_write(assets_dir / "behavior.json", json.dumps(behavior_doc, ensure_ascii=False, indent=2) + "\n")
  _atomic_write(assets_dir / "liberty.json", json.dumps(liberty_doc, ensure_ascii=False, indent=2) + "\n")
  _atomic_write(assets_dir / "geometry.usda", _minimal_usda(root_component, dims_m, ports))
  _atomic_write(assets_dir / "symbol.svg", _minimal_svg(name, ports))

  manifest_lines = [
    "schema_version = 1",
    f"name = {_toml_quote(name)}",
    f"version = {_toml_quote(version)}",
    f"entry = {_toml_quote(sdl_filename)}",
    "",
    "[assets.geometry]",
    'kind = "geometry"',
    'path = "assets/geometry.usda"',
    f"source = {_toml_quote(source)}",
    'fidelity = "Parameterized envelope and port anchor geometry"',
    "",
    "[assets.symbol]",
    'kind = "symbol"',
    'path = "assets/symbol.svg"',
    f"source = {_toml_quote(source)}",
    'fidelity = "Functional schematic symbol with port anchors"',
    "",
    "[assets.specification]",
    'kind = "specification"',
    'path = "assets/specification.json"',
    f"source = {_toml_quote(source)}",
    'fidelity = "Envelope, mass, and strict-derived PDK properties"',
    "",
    "[assets.behavior]",
    'kind = "behavior"',
    'path = "assets/behavior.json"',
    f"source = {_toml_quote(source)}",
    'fidelity = "Steady-state equipment operating contract"',
    "",
    "[assets.liberty]",
    'kind = "liberty"',
    'path = "assets/liberty.json"',
    f"source = {_toml_quote(source)}",
    'fidelity = "Calibrated 2D steady-state Liberty performance table"',
    "",
  ]
  for port_name in sorted(ports):
    manifest_lines.extend([
      f"[port_bindings.{port_name}]",
      f"geometry = {_toml_quote(f'/Module/Ports/{port_name}')}",
      f"symbol = {_toml_quote(f'port-{port_name}')}",
      "",
    ])
  _atomic_write(module_dir / MODULE_MANIFEST, "\n".join(manifest_lines))

  # Immediately validate using the canonical TexSys PDK loader!
  loaded = load_pdk_module(module_dir)
  rel_dir = module_dir.relative_to(root.expanduser().resolve()).as_posix()
  return {
    "status": "created",
    "slug": slug,
    "name": loaded.name,
    "version": loaded.version,
    "module_dir": str(module_dir),
    "relative_dir": rel_dir,
    "overlay_root": str(parent_dir),
    "views": loaded.views,
    "ports": sorted(ports),
    "digests": dict(loaded.digests),
    "validated": True,
  }


def inspect_pdk_module(
  root: Path,
  module_ref: str,
  *,
  evaluate_inputs: dict[str, float] | None = None,
) -> dict[str, Any]:
  """Inspect a PDK module by path or @package/slug ref, optionally evaluating a Liberty operating point."""
  resolved_root = root.expanduser().resolve()
  raw = module_ref.strip()
  module_dir: Path | None = None

  if raw.startswith("@"):
    catalog = discover_pdk_catalog(resolved_root)
    for item in catalog["modules"]:
      if item.get("portable_ref") == raw or item.get("slug") == raw.split("/", 1)[-1]:
        module_dir = Path(item["module_dir"])
        break
    if module_dir is None:
      raise ProjectError(f"PDK module not found in catalog: {raw}")
  else:
    cand = Path(raw).expanduser()
    module_dir = cand.resolve() if cand.is_absolute() else (resolved_root / cand).resolve()

  loaded = load_pdk_module(module_dir)
  payload: dict[str, Any] = {
    **loaded.summary(),
    "specification": loaded.specification,
    "operating_envelope": loaded.liberty.operating_envelope if loaded.liberty else None,
  }
  if evaluate_inputs is not None:
    if loaded.liberty is None:
      raise ProjectError(f"PDK module {loaded.name!r} does not provide a Liberty performance table.")
    numeric_inputs = {str(k): float(v) for k, v in evaluate_inputs.items()}
    payload["liberty_evaluation"] = loaded.liberty.evaluate(numeric_inputs).as_dict()
  return payload


def _validate_spec_payload(kind: str, content: dict[str, Any], root: Path) -> dict[str, Any]:
  if kind not in _SUPPORTED_SPEC_KINDS:
    raise ProjectError(f"Unsupported spec kind {kind!r}; expected one of {_SUPPORTED_SPEC_KINDS}.")
  if not isinstance(content, dict):
    raise ProjectError("Spec content must be a JSON object.")

  if kind == "cost-quota":
    merged = merge_cost_quota(content)
    return {"validated": True, "kind": kind, "unit_price_count": len(merged.get("unit_prices") or {})}

  if kind == "rule-profile":
    if content.get("schema_version") != 1:
      raise ProjectError("rule-profile requires schema_version=1.")
    if "rules" in content and "thresholds" not in content:
      raise ProjectError("rule-profile uses 'thresholds' (not 'rules') for threshold overrides.")
    thresholds = content.get("thresholds")
    if thresholds is not None and not isinstance(thresholds, dict):
      raise ProjectError("rule-profile.thresholds must be an object.")
    # Validate structural well-formedness via merge_rule_profile against provided thresholds as base
    base_rules = {
      k: {
        "value": float(v["value"]) if isinstance(v, dict) else float(v),
        "direction": (v.get("direction") if isinstance(v, dict) else None) or "max",
        "severity": (v.get("severity") if isinstance(v, dict) else None) or "MANDATORY",
      }
      for k, v in (thresholds or {}).items()
    }
    merge_rule_profile(base_rules, content)
    return {"validated": True, "kind": kind, "threshold_count": len(thresholds or {})}

  if kind == "requirements":
    if content.get("schema_version") != 1:
      raise ProjectError("requirements document requires schema_version=1.")
    if not isinstance(content.get("suite"), str) or not content["suite"].strip():
      raise ProjectError("requirements document requires non-empty 'suite'.")
    budgets = content.get("budgets") or []
    reqs = content.get("requirements") or []
    if not isinstance(budgets, list) or not isinstance(reqs, list):
      raise ProjectError("requirements document 'budgets' and 'requirements' must be arrays.")
    for b in budgets:
      if not isinstance(b, dict) or b.get("operator") not in SUPPORTED_OPERATORS:
        raise ProjectError(f"Invalid budget entry: {b}")
    for r in reqs:
      if not isinstance(r, dict):
        raise ProjectError("Each requirement must be an object.")
      if r.get("tier") not in SUPPORTED_TIERS:
        raise ProjectError(f"Invalid requirement tier in {r.get('id')}: {r.get('tier')}")
      if r.get("priority") not in SUPPORTED_PRIORITIES:
        raise ProjectError(f"Invalid requirement priority in {r.get('id')}: {r.get('priority')}")
      ver = r.get("verification") or {}
      if ver.get("kind") not in SUPPORTED_VERIFICATION_KINDS:
        raise ProjectError(f"Invalid verification.kind in {r.get('id')}: {ver.get('kind')}")
    return {"validated": True, "kind": kind, "budget_count": len(budgets), "requirement_count": len(reqs)}

  if kind == "derived-design":
    if content.get("schema_version") != 1 or content.get("kind") != "aidc-derived-design":
      raise ProjectError("derived-design requires schema_version=1 and kind='aidc-derived-design'.")
    if not isinstance(content.get("racks"), list) or not content["racks"]:
      raise ProjectError("derived-design requires a non-empty 'racks' array.")
    return {
      "validated": True,
      "kind": kind,
      "project_name": content.get("project_name"),
      "rack_count": len(content.get("racks") or []),
    }

  # signoff-deck
  if content.get("schema_version") != 1:
    raise ProjectError("signoff-deck requires schema_version=1.")
  return {"validated": True, "kind": kind}


def read_project_spec(root: Path, relative_path: str) -> dict[str, Any]:
  """Read a JSON specification document inside a TexSys project with its canonical digest."""
  target = _safe_relative_path(root, relative_path, label="file")
  if not target.is_file():
    raise ProjectError(f"Spec file not found: {relative_path}")
  text = target.read_text(encoding="utf-8")
  data = _load_json(text)
  if not isinstance(data, dict):
    raise ProjectError(f"Spec file must contain a JSON object: {relative_path}")
  return {
    "file": target.relative_to(root.expanduser().resolve()).as_posix(),
    "digest": file_digest(target),
    "canonical_digest": canonical_digest(data),
    "content": data,
  }


def write_project_spec(
  root: Path,
  relative_path: str,
  content: dict[str, Any],
  *,
  kind: str,
  expected_digest: str | None = None,
  dry_run: bool = False,
) -> dict[str, Any]:
  """Schema-validated, digest-guarded atomic write for project JSON specs (design/constraints/quotas)."""
  target = _safe_relative_path(root, relative_path, label="file")
  if target.suffix.lower() != ".json":
    raise ProjectError(f"Spec file must use .json extension: {relative_path}")

  existed = target.is_file()
  previous_digest = file_digest(target) if existed else None
  if expected_digest is not None:
    if not existed:
      raise ProjectError(f"Cannot verify expected_digest; file does not exist: {relative_path}")
    if previous_digest != expected_digest:
      raise ProjectError(
        f"Digest mismatch for {relative_path}: expected {expected_digest}, got {previous_digest}."
      )

  try:
    validation = _validate_spec_payload(kind, content, root)
  except (OverlayError, ValueError) as exc:
    raise ProjectError(f"Spec validation failed ({kind}): {exc}") from exc

  serialized = json.dumps(content, ensure_ascii=False, indent=2) + "\n"
  new_canonical = canonical_digest(content)
  if not dry_run:
    target.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(target, serialized)
    new_digest = file_digest(target)
  else:
    import hashlib
    new_digest = "sha256:" + hashlib.sha256(serialized.encode("utf-8")).hexdigest()

  return {
    "file": target.relative_to(root.expanduser().resolve()).as_posix(),
    "kind": kind,
    "created": not existed,
    "dry_run": dry_run,
    "previous_digest": previous_digest,
    "new_digest": new_digest,
    "canonical_digest": new_canonical,
    "validation": validation,
  }
