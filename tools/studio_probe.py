"""Invoke the real desktop file and domain services during end-to-end verification."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


class ProbeError(RuntimeError):
  def __init__(self, message, status):
    super().__init__(message)
    self.status = status


def _js_runtime() -> str:
  runtime = shutil.which("bun") or shutil.which("node")
  if not runtime:
    raise RuntimeError("A JavaScript runtime (bun or node) is required for studio_probe.")
  return runtime


@contextmanager
def studio_probe():
  script = Path(__file__).with_suffix(".mjs")
  with subprocess.Popen([_js_runtime(), str(script)], env={**os.environ, "TEXSYS_PYTHON": sys.executable}, stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, text=True, encoding="utf-8") as probe:
    def request(root, method, *, build=None, query=None, body=None, **params):
      frame = {"root": str(root.resolve()), "method": method, "build": build, "query": query or {}, "body": body or {}}
      if method.startswith(("workspace.", "domain.")):
        frame["params"] = {**params, "query": query or {}, "body": body or {}}

      probe.stdin.write(json.dumps(frame) + "\n")
      probe.stdin.flush()
      response = probe.stdout.readline()
      if not response:
        raise RuntimeError(f"Desktop probe exited during {method} ({probe.poll()})")
      packet = json.loads(response)
      if "error" in packet:
        raise ProbeError(packet["error"], packet.get("status"))
      return packet["value"]
    try:
      yield request
    finally:
      probe.stdin.close()
      try:
        if probe.wait(timeout=20):
          raise RuntimeError(f"Desktop probe exited with status {probe.returncode}")
      except subprocess.TimeoutExpired:
        probe.kill()
        probe.wait()
        raise
