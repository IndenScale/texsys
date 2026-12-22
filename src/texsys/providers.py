"""Domain-neutral SPI discovery helpers for optional capability and showcase providers."""

from __future__ import annotations

from importlib import metadata
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from texsys.packages import project_packages
from texsys.project import ProjectError


def _load_entry_point(group: str, name: str | None = None) -> Any:
  entries = sorted(metadata.entry_points(group=group), key=lambda item: item.name)
  if name is not None:
    matched = [item for item in entries if item.name == name]
    if matched:
      obj = matched[0].load()
      return obj() if callable(obj) else obj
  if entries:
    obj = entries[0].load()
    return obj() if callable(obj) else obj
  raise ProjectError(
    f"PROVIDER-MISSING: no provider registered for entry-point group {group!r}"
    + (f" (requested {name!r})" if name else "")
    + "."
  )


def load_synthesis_provider(name: str = "datacenter") -> Any:
  """Discover a dual-loop synthesis provider via ``texsys.synthesis`` entry points."""
  return _load_entry_point("texsys.synthesis", name)


def load_control_factories() -> int:
  """Register all control block factories exposed via ``texsys.control_factories``."""
  count = 0
  for item in sorted(metadata.entry_points(group="texsys.control_factories"), key=lambda ep: ep.name):
    fn = item.load()
    if callable(fn):
      fn()
      count += 1
  return count


def load_cosim_provider(workspace: Path | None = None) -> Any:
  """Load a co-simulation provider, preferring the workspace's locked packages (ADR-0025)."""
  if workspace is not None:
    try:
      for pkg in project_packages(workspace):
        provider = pkg.cosim_provider()
        if provider is not None:
          return provider
    except Exception:
      pass
  return _load_entry_point("texsys.cosim_providers", "datacenter")


def load_rl_env_provider(name: str = "aidc") -> Any:
  """Discover an RL Gym environment provider via ``texsys.rl_envs`` entry points."""
  return _load_entry_point("texsys.rl_envs", name)


def load_showcase_provider(name: str = "default") -> Any:
  """Discover showcase / trace-animation provider via ``texsys.showcase`` entry points."""
  return _load_entry_point("texsys.showcase", name)


def load_shell_provider(name: str = "structure") -> Any:
  """Discover building shell evaluation/build provider via ``texsys.shell`` entry points."""
  return _load_entry_point("texsys.shell", name)


def load_power_provider(name: str = "default") -> Any:
  """Discover Power Domain & electrical ancillary solver provider via ``texsys.power`` entry points."""
  return _load_entry_point("texsys.power", name)


def load_thermal_provider(name: str = "default") -> Any:
  """Discover Thermal (Air & Liquid Cooling) solver provider via ``texsys.thermal`` entry points."""
  return _load_entry_point("texsys.thermal", name)


def load_fire_lightning_provider(name: str = "default") -> Any:
  """Discover Fire Suppression, Lightning SPD & Grounding solver provider via ``texsys.fire_lightning`` entry points."""
  return _load_entry_point("texsys.fire_lightning", name)


def load_seismic_nvh_provider(name: str = "default") -> Any:
  """Discover Seismic, 3g Transport Shock, NVH & L3 Corner-Casting FEM provider via ``texsys.seismic_nvh`` entry points."""
  return _load_entry_point("texsys.seismic_nvh", name)


def make_provider_namespace(**attrs: Any) -> SimpleNamespace:
  """Helper for provider modules returning immutable attribute bundles."""
  return SimpleNamespace(**attrs)
