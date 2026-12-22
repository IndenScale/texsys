"""Domain-neutral SPI facade for optional RL Gym environments (see texsys.providers)."""
# ruff: noqa: F822

from __future__ import annotations

from typing import Any

from texsys.providers import load_rl_env_provider

__all__ = [
  "ACTION_BOUNDS",
  "ScenarioSpec",
  "TexSysGymEnv",
  "sample_procedural_scenario",
]


def sample_procedural_scenario(seed: int, split: str) -> Any:
  return load_rl_env_provider().sample_procedural_scenario(seed, split)


class TexSysGymEnv:
  """Lazy SPI proxy for the registered ``texsys.rl_envs`` environment class."""

  def __new__(cls, *args: Any, **kwargs: Any) -> Any:
    return load_rl_env_provider(workspace=kwargs.get("repo_root")).TexSysGymEnv(*args, **kwargs)


def ScenarioSpec(*args: Any, **kwargs: Any) -> Any:
  return load_rl_env_provider().ScenarioSpec(*args, **kwargs)


def __getattr__(name: str) -> Any:
  if name == "ACTION_BOUNDS":
    return load_rl_env_provider().ACTION_BOUNDS
  raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
  return sorted(set(globals()) | set(__all__))
