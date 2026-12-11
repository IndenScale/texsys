"""Automated package topology and boundary guards (ADR-0025 & ADR-0044)."""

from __future__ import annotations

from pathlib import Path
import tomllib

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
PACKAGES_DIR = ROOT / "packages"
NON_CAPABILITY_WORKSPACE_DISTS = {"texsys-showcase"}

REMOVED_LEGACY_PACKAGES = {
  "diagram-elk",
  "sheet",
  "hvac-bom",
  "hvac-checks",
  "hvac-diagram",
  "hvac-dynamics",
  "hvac-formatter",
  "hvac-graphics",
  "hvac-linter",
}


def _workspace_package_dirs() -> list[Path]:
  return sorted(p for p in PACKAGES_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))


def test_consolidated_legacy_micro_packages_remain_removed() -> None:
  present = {p.name for p in _workspace_package_dirs()}
  assert present.isdisjoint(REMOVED_LEGACY_PACKAGES)


def test_root_pyproject_and_packages_readme_cover_every_workspace_package() -> None:
  root_toml = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
  dev_reqs = {
    Requirement(item).name
    for item in root_toml["dependency-groups"]["dev"]
    if Requirement(item).name.startswith("texsys-")
  }
  uv_sources = set(root_toml["tool"]["uv"]["sources"])
  readme_text = (PACKAGES_DIR / "README.md").read_text(encoding="utf-8")
  catalog_text = (ROOT / "docs-site" / "docs" / "packages" / "catalog.md").read_text(encoding="utf-8")

  dist_names: set[str] = set()
  for pkg_dir in _workspace_package_dirs():
    pkg_toml = tomllib.loads((pkg_dir / "pyproject.toml").read_text(encoding="utf-8"))
    dist_name = pkg_toml["project"]["name"]
    dist_names.add(dist_name)
    assert dist_name in readme_text, f"{dist_name} missing from packages/README.md"
    assert f"{pkg_dir.name}/" in readme_text, f"{pkg_dir.name}/ missing from packages/README.md"
    assert f"`packages/{pkg_dir.name}`" in catalog_text, f"packages/{pkg_dir.name} missing from docs-site catalog.md"

  for legacy in REMOVED_LEGACY_PACKAGES:
    assert f"`packages/{legacy}`" not in catalog_text, f"removed {legacy} still in docs-site catalog.md"

  assert dist_names == (uv_sources - NON_CAPABILITY_WORKSPACE_DISTS)
  assert dist_names == (dev_reqs - NON_CAPABILITY_WORKSPACE_DISTS)


def test_ide_plugins_and_design_packages_preserve_adr0025_boundaries() -> None:
  for pkg_dir in _workspace_package_dirs():
    pkg_toml = tomllib.loads((pkg_dir / "pyproject.toml").read_text(encoding="utf-8"))
    entry_points = pkg_toml.get("project", {}).get("entry-points", {})
    texsys_manifest = pkg_dir / "texsys.toml"

    if pkg_dir.name.startswith("studio-"):
      assert not texsys_manifest.exists(), f"IDE plugin {pkg_dir.name} must not define texsys.toml"
      assert "texsys.packages" not in entry_points
    else:
      assert texsys_manifest.is_file(), f"Design package {pkg_dir.name} must define texsys.toml"
      manifest = tomllib.loads(texsys_manifest.read_text(encoding="utf-8"))
      assert manifest["project"]["name"] == pkg_dir.name
      pkg_meta = manifest["package"]
      kind = pkg_meta.get("kind")
      exports = pkg_meta.get("exports", {}).get("components", [])
      if kind == "component":
        assert exports, f"Component package {pkg_dir.name} must declare package.exports.components"
      else:
        assert kind == "capability", f"Unexpected package.kind in {pkg_dir.name}: {kind!r}"
        assert not exports, f"Capability package {pkg_dir.name} must not export components"


def test_datacenter_never_reaches_into_datacenter_reference_sources() -> None:
  dc_src = PACKAGES_DIR / "datacenter" / "src"
  for py_file in dc_src.rglob("*.py"):
    content = py_file.read_text(encoding="utf-8")
    assert "datacenter-reference" not in content, f"{py_file} references datacenter-reference"
    assert "texsys_datacenter_reference" not in content, f"{py_file} imports texsys_datacenter_reference"
