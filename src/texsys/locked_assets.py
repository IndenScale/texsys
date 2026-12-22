"""Resolve project asset references against the verified, complete lock only."""

from __future__ import annotations

from pathlib import Path
import re
import tomllib

from texsys.dependencies import lock_project
from texsys.evidence import canonical_digest, file_digest
from texsys.project import ProjectError, inspect_project


def locked_package_roots(project: Path) -> dict[str, Path]:
  root = project.expanduser().resolve()
  if (root / "texsys.lock").is_symlink() or (root / "texsys.toml").is_symlink():
    raise ProjectError("Project dependency inputs must not be symlinks.")
  return {p.name: p.root for p in lock_project(root, check=True).packages}


_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"


def locked_module(roots: dict[str, Path], ref: str) -> Path:
  """Only portable package references are valid. Never search parents or sys.path."""
  match = re.fullmatch(rf"@({_NAME})/({_NAME})", ref) or re.fullmatch(
    rf"packages/({_NAME})/src/library/modules/({_NAME})", ref
  )
  if not match:
    raise ProjectError(f"PDK-INVALID-REFERENCE: {ref!r}")
  name, slug = match.groups()
  if name not in roots:
    raise ProjectError(f"PDK-NOT-LOCKED: {name}")
  package = roots[name]
  project = inspect_project(package)
  if project is None:
    raise ProjectError(f"PDK-PACKAGE-MISSING: {name}")
  folder = package / project.source / "library" / "modules" / slug
  if folder.resolve() != folder or not (folder / "module.toml").is_file():
    raise ProjectError(f"PDK-MODULE-MISSING: {ref}")
  return folder


def project_module_digest(project: Path, ref: str) -> str:
  """Hash all relative names and bytes, including the manifest and any views."""
  if not re.fullmatch(rf"pdk-overlays/{_NAME}", ref):
    raise ProjectError(f"PDK-INVALID-REFERENCE: {ref!r}")
  folder = project.resolve() / ref
  if folder.resolve() != folder or not (folder / "module.toml").is_file() or any(
    child.is_symlink() for child in folder.rglob("*")
  ):
    raise ProjectError(f"PDK-INVALID-PROJECT-SOURCE: {ref}")
  return canonical_digest({child.relative_to(folder).as_posix(): file_digest(child)
                           for child in sorted(folder.rglob("*")) if child.is_file()})


def local_module(project: Path, ref: str) -> Path:
  """Verify an explicit local source pin without admitting ambient or sibling overlays."""
  digest = project_module_digest(project, ref)
  locked_package_roots(project)
  pins = tomllib.loads((project / "texsys.lock").read_text(encoding="utf-8")).get("pdk_sources", {})
  folder = project.resolve() / ref
  if pins.get(folder.name) != digest:
    raise ProjectError(f"PDK-SOURCE-NOT-LOCKED: {ref} ({digest})")
  return folder


def locked_catalog(project_root: Path, referenced: list[str], provider: str, provider_file: str) -> dict[str, Path]:
  """Resolve legacy bare module slugs uniquely inside the verified project closure."""
  roots = locked_package_roots(project_root)
  if provider not in roots or not Path(provider_file).resolve().is_relative_to(roots[provider] / "src"):
    raise ProjectError(f"Project must load its locked {provider} provider.")
  catalog: dict[str, Path] = {}
  for name, package in sorted(roots.items()):
    project = inspect_project(package)
    if project is None:
      raise ProjectError(f"PDK-PACKAGE-MISSING: {name}")
    modules = package / project.source / "library" / "modules"
    for slug in referenced:
      if not re.fullmatch(_NAME, slug):
        raise ProjectError(f"PDK-INVALID-REFERENCE: {slug!r}")
      if not (modules / slug / "module.toml").is_file():
        continue
      if slug in catalog:
        raise ProjectError(f"PDK-AMBIGUOUS-MODULE: {slug}")
      catalog[slug] = locked_module(roots, f"@{name}/{slug}")
  return catalog
