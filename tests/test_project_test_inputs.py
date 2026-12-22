"""The standard test report must be comparable with the build input revision."""
import json
from pathlib import Path
import shutil

import pytest

from texsys import execution
from texsys.dependencies import lock_project
from texsys.packages import TexsysPackage
from texsys.project import ProjectError
from texsys.solver import Solution, TestResult as Result
from texsys.targets import TargetDefinition, TargetResult


class Probe(TexsysPackage):
  name = "input-probe"
  version = "1.0.0"

  def __init__(self, edit=None):
    self.edit = edit

  def test(self, root):
    if self.edit:
      self.edit(root)
    return (Result("probe", "pass", Solution("pass", {}, "probe", "fixture"), ()),)

  def targets(self):
    return (TargetDefinition("probe:build", self.name, self.version, lambda ctx: TargetResult()),)


@pytest.fixture
def project(tmp_path):
  root = tmp_path / "probe"
  shutil.copytree(Path(__file__).parents[1] / "examples/minimal", root, ignore=shutil.ignore_patterns("build"))
  (root / "assets").mkdir(exist_ok=True)
  (root / "assets/input").write_text("A")
  lock_project(root)
  return root


def test_test_and_build_share_input_identity(project, monkeypatch):
  monkeypatch.setattr(execution, "project_packages", lambda root: (Probe(),))
  build = json.loads(execution.build_project(project, ("probe:build",)).report.read_text())
  first = json.loads(execution.test_project(project).report.read_text())
  assert first["input_digest"] == build["input_digest"]
  assert first["inputs"] == build["inputs"]
  assert first["status"] == "pass"
  (project / "assets/input").write_text("B")
  updated = json.loads(execution.test_project(project).report.read_text())
  assert updated["input_digest"] != first["input_digest"]
  assert updated["results"] == first["results"]


@pytest.mark.parametrize("name", ["assets/input", "src/system.sdl.json", "texsys.lock", "texsys.toml"])
def test_input_drift_cannot_issue_a_pass(project, monkeypatch, name):
  def edit(root):
    (root / name).write_text("changed")
  monkeypatch.setattr(execution, "project_packages", lambda root: (Probe(edit),))
  with pytest.raises(ProjectError, match="inputs changed"):
    execution.test_project(project)
  assert not (project / "build/tests/results.json").exists()


def test_out_of_tree_dependency_drift_invalidates_test(project, monkeypatch):
  dep = project.parent / "dep"
  dep.mkdir()
  (dep / "texsys.toml").write_text(
    'schema_version = 1\n[project]\nname = "dep"\nversion = "1.0.0"\n'
    '[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n'
  )
  (dep / "assets").mkdir()
  (dep / "src").mkdir()
  data = dep / "src/model.json"
  data.write_text("{}")
  with (project / "texsys.toml").open("a") as stream:
    stream.write('\n[dependencies]\ndep = { path = "../dep", version = "1.0.0" }\n')
  lock_project(project)
  monkeypatch.setattr(execution, "project_packages", lambda root: (Probe(lambda _: data.write_text('{"x":1}')),))
  with pytest.raises(ProjectError, match="out of date"):
    execution.test_project(project)
  assert not (project / "build/tests/results.json").exists()
