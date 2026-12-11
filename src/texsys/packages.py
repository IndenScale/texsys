"""Discover and invoke domain packages without importing domain concepts."""

from importlib import metadata
from pathlib import Path
from typing import Any

from texsys.formal import Diagnostic


class TexsysPackage:
  name = "unnamed"
  version = "0.0.0"

  def check(self, root: Path) -> tuple[Diagnostic, ...]:
    return ()

  def format(self, root: Path, check: bool = False, diff: bool = False) -> Any | None:
    return None

  def targets(self) -> tuple[Any, ...]:
    return ()

  def engineering_adapters(self) -> tuple[Any, ...]:
    """Contribute explicit change inputs, impact explanations and engineering checks."""
    return ()

  def layout_generators(self) -> tuple[Any, ...]:
    """Contribute texsys.layouts.LayoutGenerator producers; results are written back as explicit records."""
    return ()

  def build(self, root: Path) -> tuple[str, ...]:
    """Deprecated package-wide entry point; selected targets use targets()."""
    return ()

  def test(self, root: Path) -> tuple[Any, ...]:
    return ()

  def simulate(self, root: Path, kind: str) -> Any | None:
    return None

  def evaluate(self, root: Path, scenario: Path, backend: str) -> Any | None:
    """Evaluate an explicit behavior scenario; None means this package does not own it."""
    return None

  def judge_provider(self) -> Any | None:
    """Contribute a domain verification/valuation adapter for `texsys judge`."""
    return None

  def cosim_provider(self) -> Any | None:
    """Contribute a co-simulation adapter `(cosim_module, (PidTuning, StagingConfig))`."""
    return None


def installed_packages() -> tuple[TexsysPackage, ...]:
  packages: list[TexsysPackage] = []
  names: set[str] = set()
  entry_points = metadata.entry_points(group="texsys.packages")
  for entry_point in sorted(entry_points, key=lambda item: item.name):
    package = entry_point.load()
    if not isinstance(package, TexsysPackage):
      raise TypeError(f"Invalid texsys package entry point: {entry_point.name}")
    if package.name in names:
      raise ValueError(f"Duplicate texsys package: {package.name}")
    names.add(package.name)
    packages.append(package)
  return tuple(packages)


def project_packages(root: Path, *, installed=None, locked_only: bool = True) -> tuple[TexsysPackage, ...]:
  """Use only the declared and verified project dependency graph.

  The legacy ``installed`` / ``locked_only`` arguments cannot enable ambient
  discovery. IDE extensions and host distributions never add project tools.
  """
  from texsys.package_runtime import load_project_packages
  return load_project_packages(root)


def runtime_status(root: Path) -> dict:
  """Describe locked runtime availability without executing package code."""
  from texsys.package_runtime import runtime_status as inspect_runtime
  return inspect_runtime(root)
