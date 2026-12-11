"""Pytest fixtures keeping locked design-package runtime state isolated across tests."""

from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest

if os.environ.get("PYTEST_XDIST_WORKER"):
  # Prevent TBB/BLAS/internal build thread oversubscription across xdist workers.
  for _var in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "TEXSYS_BUILD_JOBS",
  ):
    os.environ.setdefault(_var, "1")

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolate_locked_package_runtime(request):
  import texsys.package_runtime as pr

  referenced_roots = set()
  if request.module is not None:
    for obj in request.module.__dict__.values():
      mod_name = getattr(obj, "__module__", None)
      if isinstance(mod_name, str) and mod_name.startswith("texsys_"):
        referenced_roots.add(mod_name.split(".")[0])

  before_mods = set(sys.modules)
  before_owners = dict(pr._OWNERS)
  before_loaded = dict(pr._LOADED)
  before_sources = dict(pr._SOURCES)
  displaced = {}

  for name, module in tuple(sys.modules.items()):
    root_name = name.split(".")[0]
    if root_name in referenced_roots:
      continue
    file = getattr(module, "__file__", None)
    if (
      name.startswith("texsys_")
      and file
      and Path(file).resolve().is_relative_to(ROOT / "packages")
    ) or root_name in before_owners:
      displaced[name] = module
      sys.modules.pop(name, None)

  pr._OWNERS.clear()
  pr._LOADED.clear()
  pr._SOURCES.clear()
  yield
  active_owners = set(pr._OWNERS)
  pr._OWNERS.clear()
  pr._OWNERS.update(before_owners)
  pr._LOADED.clear()
  pr._LOADED.update(before_loaded)
  pr._SOURCES.clear()
  pr._SOURCES.update(before_sources)
  for name in list(sys.modules):
    root_name = name.split(".")[0]
    if name not in before_mods and (name.startswith("texsys_") or root_name in active_owners):
      sys.modules.pop(name, None)
  sys.modules.update(displaced)
