"""Unified HVAC engineering capability package (ADR-0044)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from texsys.formal import Diagnostic, FormatResult
from texsys.packages import TexsysPackage
from texsys.targets import TargetDefinition

from .bom import HvacBomPackage
from .checks import HvacChecksPackage
from .diagram import HvacDiagramPackage
from .dynamics import HvacDynamicsPackage, has_physics
from .formatter import HvacFormatterPackage
from .linter import HvacStaticChecksPackage


class HvacPackage(TexsysPackage):
  name = "hvac"
  version = "0.2.0"

  def __init__(self) -> None:
    self._linter = HvacStaticChecksPackage()
    self._formatter = HvacFormatterPackage()
    self._checks = HvacChecksPackage()
    self._bom = HvacBomPackage()
    self._dynamics = HvacDynamicsPackage()
    self._diagram = HvacDiagramPackage()
    for delegate in (
      self._linter,
      self._formatter,
      self._checks,
      self._bom,
      self._dynamics,
      self._diagram,
    ):
      delegate.name = self.name
      delegate.version = self.version

  def check(self, root: Path) -> tuple[Diagnostic, ...]:
    static_diags = self._linter.check(root)
    bom_diags = () if static_diags else self._bom.check(root)
    physics_diags = self._dynamics.check(root)
    return (*static_diags, *bom_diags, *physics_diags)

  def format(self, root: Path, check: bool = False, diff: bool = False) -> FormatResult | None:
    return self._formatter.format(root, check=check, diff=diff)

  def targets(self) -> tuple[TargetDefinition, ...]:
    return (
      *self._formatter.targets(),
      *self._checks.targets(),
      *self._bom.targets(),
      *self._dynamics.targets(),
      *self._diagram.targets(),
    )

  def engineering_adapters(self) -> tuple[Any, ...]:
    return (
      *self._checks.engineering_adapters(),
      *self._dynamics.engineering_adapters(),
    )

  def build(self, root: Path) -> tuple[str, ...]:
    return self._formatter.build(root)

  def test(self, root: Path) -> tuple[Any, ...]:
    return self._checks.test(root)

  def evaluate(self, root: Path, scenario: Path, backend: str, *, pex_mode: str = "auto") -> Any | None:
    return self._dynamics.evaluate(root, scenario, backend, pex_mode=pex_mode)


package = HvacPackage()

__all__ = ["HvacPackage", "has_physics", "package"]
