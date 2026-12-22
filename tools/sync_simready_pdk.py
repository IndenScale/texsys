"""Unidirectional SSOT -> SimReady OpenUSD PDK surface projector and drift verifier."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from pxr import Usd

from texsys.asset_tiers import validate_visual_usd
from texsys.simready_adapter import (
  check_pdk_simready_projection,
  inspect_simready_usd,
  project_pdk_simready_surface,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
VENDOR_PDK_DIR = REPO_ROOT / "packages" / "aidc-vendor-pdk" / "src" / "library" / "modules"
STRUCTURE_SHELL_DIR = REPO_ROOT / "packages" / "structure" / "src" / "library" / "modules"
OCP_PDK_DIR = REPO_ROOT / "packages" / "ocp-pdk" / "src" / "library" / "modules"
ELECTRICAL_PDK_DIR = REPO_ROOT / "packages" / "electrical" / "src" / "library" / "modules"
THERMAL_PDK_DIR = REPO_ROOT / "packages" / "hvac-equipment" / "src" / "library" / "modules"

OCP_POWER_SLUGS = (
  "ocp-busway-tap-ac",
  "ocp-mt-diablo-power-rack-800vdc",
  "orv3-bbu-shelf-15kw",
  "orv3-busbar-48v-hpr",
  "orv3-hpr-v2-power-shelf-72kw",
  "orv3-power-shelf-33kw",
)


def _discover_targets() -> tuple[list[Path], list[Path], list[Path], list[Path], list[Path]]:
  vendor_mods = sorted(
    p for p in VENDOR_PDK_DIR.iterdir() if p.is_dir() and (p / "module.toml").is_file()
  )
  shell_mods = sorted(
    p for p in STRUCTURE_SHELL_DIR.iterdir()
    if p.is_dir() and p.name.startswith("shell-") and (p / "module.toml").is_file()
  )
  ocp_power_mods = sorted(
    OCP_PDK_DIR / slug for slug in OCP_POWER_SLUGS if (OCP_PDK_DIR / slug / "module.toml").is_file()
  )
  elec_mods = sorted(
    p for p in ELECTRICAL_PDK_DIR.iterdir()
    if p.is_dir() and p.name.startswith("elec-") and (p / "module.toml").is_file()
  )
  therm_mods = sorted(
    p for p in THERMAL_PDK_DIR.iterdir()
    if p.is_dir() and p.name.startswith("therm-") and (p / "module.toml").is_file()
  )
  return vendor_mods, shell_mods, ocp_power_mods, elec_mods, therm_mods


def _verify_external_payload_isolation(ext_path: Path) -> list[str]:
  issues: list[str] = []
  if not ext_path.is_file():
    return [f"Missing external payload: {ext_path}"]
  st = Usd.Stage.Open(str(ext_path))
  root = st.GetDefaultPrim() or st.GetPrimAtPath("/Module")
  if not root or not root.IsValid():
    return [f"External payload missing root prim: {ext_path}"]
  rep = root.GetAttribute("texsys:representation").Get() if root.HasAttribute("texsys:representation") else None
  eng = root.GetAttribute("texsys:engineeringValid").Get() if root.HasAttribute("texsys:engineeringValid") else None
  if rep != "promo_mesh" or eng is not False:
    issues.append(f"{ext_path} must declare promo_mesh & engineeringValid=false (got {rep!r}, {eng!r})")
  return issues


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--write", action="store_true", help="Project SSOT -> SimReady USD surface for all PDK modules.")
  mode.add_argument("--check", action="store_true", help="Check all PDK modules for SimReady surface drift.")
  args = parser.parse_args(argv)

  vendor_mods, shell_mods, ocp_power_mods, elec_mods, therm_mods = _discover_targets()
  if args.write:
    for mod in vendor_mods + ocp_power_mods + elec_mods + therm_mods:
      project_pdk_simready_surface(mod, write=True, include_visual=True, update_manifest=True)
    for mod in shell_mods:
      project_pdk_simready_surface(mod, write=True, include_visual=False, update_manifest=False)
    print(
      f"Projected SimReady USD surface for {len(vendor_mods)} vendor PDK, {len(ocp_power_mods)} ocp power, "
      f"{len(elec_mods)} electrical, {len(therm_mods)} thermal, and {len(shell_mods)} shell modules."
    )
    return 0

  failures: list[str] = []
  all_mods = vendor_mods + shell_mods + ocp_power_mods + elec_mods + therm_mods
  for mod in all_mods:
    check_visual = mod.parent != STRUCTURE_SHELL_DIR
    chk = check_pdk_simready_projection(mod, check_visual=check_visual)
    if chk["status"] != "pass":
      failures.extend(f"{mod.name}: {issue}" for issue in chk["issues"])
    vis_path = mod / "assets" / "visual.usda"
    vis_chk = validate_visual_usd(vis_path)
    if vis_chk["status"] != "pass":
      failures.extend(f"{mod.name} visual.usda: {issue}" for issue in vis_chk["issues"])
    failures.extend(f"{mod.name}: {issue}" for issue in _verify_external_payload_isolation(mod / "assets" / "payloads" / "external.usda"))
    aif_chk = inspect_simready_usd(vis_path)
    if not aif_chk["aif_compliant"]:
      failures.extend(f"{mod.name} AIF check: {issue}" for issue in aif_chk["issues"])

  if failures:
    print("SimReady PDK projection check failed:", file=sys.stderr)
    for msg in failures:
      print(f"  - {msg}", file=sys.stderr)
    return 1

  print(
    f"OK: {len(vendor_mods)} vendor PDK + {len(ocp_power_mods)} ocp power + "
    f"{len(elec_mods)} electrical + {len(therm_mods)} thermal + {len(shell_mods)} shell modules match SSOT SimReady projection."
  )
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
