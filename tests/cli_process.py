"""Run real package integration commands in their own CLI process.

Unit tests can inject project providers directly. Integration tests must not
inherit domain modules imported by pytest collection or another project.
"""

import os
import subprocess
import sys
from types import SimpleNamespace


class ProjectCliRunner:
  def invoke(self, app, arguments, *, input=None):
    result = subprocess.run(
      [sys.executable, "-B", "-m", "texsys", *map(str, arguments)],
      input=input, capture_output=True, text=True, check=False, timeout=180,
      env={**os.environ, "NO_COLOR": "1"},
    )
    return SimpleNamespace(exit_code=result.returncode, output=result.stdout + result.stderr,
                           stdout=result.stdout, stderr=result.stderr)


class ProjectMcpRunner:
  """Run actual MCP tool dispatch with no domains inherited from pytest collection."""

  def __init__(self, root):
    self.root = root

  def handle_message(self, message):
    import json

    code = """
import json, sys
from pathlib import Path
from texsys.mcp_server import TexsysMcpServer
request = json.load(sys.stdin)
response = TexsysMcpServer(Path(sys.argv[1])).handle_message(request)
print(json.dumps(response))
"""
    result = subprocess.run(
      [sys.executable, "-B", "-c", code, str(self.root)],
      input=json.dumps(message), capture_output=True, text=True, check=True, timeout=180,
    )
    return json.loads(result.stdout.splitlines()[-1])
