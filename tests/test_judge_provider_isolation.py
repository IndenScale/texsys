"""Judge providers are isolated to the locked project dependency closure."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from texsys import judge_engine
from texsys.project import ProjectError


def test_missing_project_provider_fails_without_ambient_fallback(monkeypatch, tmp_path: Path) -> None:
  def host_packages_must_not_run():
    raise AssertionError("ambient installed package discovery was used")

  monkeypatch.setattr(judge_engine, "project_packages", lambda root: ())
  monkeypatch.setattr("texsys.packages.installed_packages", host_packages_must_not_run)

  with pytest.raises(ProjectError, match="JUDGE-PROVIDER-MISSING.*host-installed packages are never used"):
    judge_engine._discover_judge_provider(tmp_path)


def test_dependency_load_failure_is_an_explicit_diagnostic(monkeypatch, tmp_path: Path) -> None:
  def broken_dependencies(root):
    raise RuntimeError("lock content mismatch")

  monkeypatch.setattr(judge_engine, "project_packages", broken_dependencies)
  with pytest.raises(ProjectError, match="JUDGE-PROVIDER-LOAD.*lock content mismatch"):
    judge_engine._discover_judge_provider(tmp_path)


def test_provider_load_failure_names_the_declared_package(monkeypatch, tmp_path: Path) -> None:
  class BrokenPackage:
    name = "declared-domain"

    def judge_provider(self):
      raise RuntimeError("missing runtime")

  monkeypatch.setattr(judge_engine, "project_packages", lambda root: (BrokenPackage(),))
  with pytest.raises(ProjectError, match="JUDGE-PROVIDER-LOAD.*declared-domain.*missing runtime"):
    judge_engine._discover_judge_provider(tmp_path)


def test_run_judge_uses_declared_provider(monkeypatch, tmp_path: Path) -> None:
  provider = SimpleNamespace()
  package = SimpleNamespace(name="declared-domain", judge_provider=lambda: provider)
  monkeypatch.setattr(judge_engine, "project_packages", lambda root: (package,))
  monkeypatch.setattr(
    judge_engine, "inspect_project",
    lambda root: SimpleNamespace(name="isolated", source="src", assets="assets", build="build"),
  )

  assert judge_engine._discover_judge_provider(tmp_path) is provider
  with pytest.raises(ProjectError, match="JUDGE-PROVIDER-MISSING"):
    monkeypatch.setattr(judge_engine, "project_packages", lambda root: ())
    judge_engine.run_judge(tmp_path, write_outputs=False)
