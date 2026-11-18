from importlib.metadata import version as package_version
import re

from typer.testing import CliRunner

from texsys.cli import app

runner = CliRunner()


def test_help() -> None:
  result = runner.invoke(app, ["--help"])
  output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)

  assert result.exit_code == 0
  assert "Usage:" in output
  assert "--help" in output
  assert "--version" in output
  assert "init" in output
  assert "info" in output
  assert "check" in output
  assert "lint" in output
  assert "--install-completion" not in output


def test_version() -> None:
  result = runner.invoke(app, ["--version"])

  assert result.exit_code == 0
  assert result.output.strip() == f"texsys {package_version('texsys')}"


def test_unknown_option_fails() -> None:
  result = runner.invoke(app, ["--unknown"])

  assert result.exit_code != 0
  assert "No such option" in result.output


def test_studio_launches_a_window_with_an_optional_local_folder(tmp_path, monkeypatch):
  import os
  import subprocess
  import sys

  calls = []
  def launch(command, *, env):
    calls.append((command, env["TEXSYS_PYTHON"]))
    return subprocess.CompletedProcess(command, 0)
  monkeypatch.setenv("TEXSYS_STUDIO_DESKTOP", sys.executable)
  monkeypatch.setattr(subprocess, "run", launch)
  assert runner.invoke(app, ["studio"]).exit_code == 0
  assert runner.invoke(app, ["studio", "-p", str(tmp_path)]).exit_code == 0
  assert calls == [([sys.executable], sys.executable),
                   ([sys.executable, "--workspace", os.path.realpath(tmp_path)], sys.executable)]
  assert runner.invoke(app, ["studio", "-p", str(tmp_path / "missing")]).exit_code == 2
  assert len(calls) == 2
