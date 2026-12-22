"""Harbor 重放纯数据提交，不在模型进程复用测试目录。"""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

from harbor.agents.base import BaseAgent


class Replay(BaseAgent):
  @staticmethod
  def name():
    return "texsys-replay"

  def version(self):
    return "1.0.0"

  def __init__(self, logs_dir, dataset, run, **kwargs):
    super().__init__(logs_dir=logs_dir, **kwargs)
    self.source = Path(run).resolve()
    self.dataset = Path(dataset).resolve()

  async def setup(self, environment):
    pass

  async def run(self, instruction, environment, context):
    data = json.loads((self.source / "run.json").read_text())
    manifest = self.dataset / "dataset.toml"
    if "sha256:" + sha256(manifest.read_bytes()).hexdigest() != data["manifest"]:
      raise ValueError("Recorded submissions belong to another dataset.")
    entry, = [r for r in data["results"] if r["task"] == instruction.splitlines()[0].removeprefix("# ")]
    given = self.dataset / "tasks" / entry["task"] / "instruction.md"
    if "sha256:" + sha256(given.read_bytes()).hexdigest() != entry["instruction"] or given.read_text().strip() != instruction.strip():
      raise ValueError("Task question no longer matches the original trial.")
    if entry.get("interruption"):
      raise ValueError("Incomplete trial.")
    if "submission" not in entry:
      return
    index = entry["submission"]
    candidate = self.source / entry["task"] / str(index) / "design.json"
    if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size > 524288:
      raise ValueError("Invalid submission.")
    action = entry["turns"][index-1]
    if action.get("candidate") and "sha256:" + sha256(candidate.read_bytes().rstrip(b"\n")).hexdigest() != action["candidate"]:
      raise ValueError("Submission no longer matches logged digest.")
    await environment.upload_file(candidate, "/work/out/design.json")
