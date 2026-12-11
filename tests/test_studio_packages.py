"""Retired dependency endpoints do not expose or change the project."""

from domain_context import attached_domain

import pytest
from typer.testing import CliRunner

from texsys.cli import app
from texsys.project import initialize_project
from texsys.studio.sidecar import RpcError

pytestmark = pytest.mark.studio


@pytest.mark.parametrize("installed", [False, True])
def test_retired_package_method_is_unknown_and_preserves_project(tmp_path, installed):
  project = tmp_path / "project"
  initialize_project(project)
  if installed:
    vendor = tmp_path / "vendor"
    initialize_project(vendor)
    manifest = vendor / "texsys.toml"
    manifest.write_text(manifest.read_text().replace("[project]", '[project]\nversion = "1.0"'))
    added = CliRunner().invoke(app, ["add", str(vendor), "-p", str(project)])
    assert added.exit_code == 0, added.output

  def files():
    return {path.relative_to(project).as_posix(): path.read_bytes()
            for path in project.rglob("*") if path.is_file()}

  with attached_domain(project) as request:
    before = files()
    with pytest.raises(RpcError) as missing:
      request("domain.packages", body={"action": "sync"})
    assert missing.value.code == "METHOD_NOT_FOUND"
    assert files() == before
