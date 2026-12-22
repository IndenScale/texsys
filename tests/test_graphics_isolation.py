"""验证图形依赖只来自锁内源码的工作区。测试扰动均在临时副本。"""

import json
from pathlib import Path
import shutil

import pytest

from texsys_diagram import elk
from texsys_hvac import graphics

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated(tmp_path, monkeypatch):
  workspace = tmp_path / "checkout"
  for module in (elk, graphics):
    origin = Path(module.__file__).resolve()
    target = workspace / origin.relative_to(ROOT)
    target.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(origin, target)
    monkeypatch.setattr(module, "__file__", str(target))
  shutil.copyfile(ROOT / "bun.lock", workspace / "bun.lock")
  shutil.copyfile(
    ROOT / "packages/diagram/src/texsys_diagram/backend-lock.json", Path(elk.__file__).with_name("backend-lock.json")
  )
  assets = Path(graphics.__file__).with_name("assets")
  shutil.copytree(ROOT / "packages/hvac/src/texsys_hvac/assets", assets)
  for name in ("react", "react-dom", "scheduler", "elkjs"):
    shutil.copytree(ROOT / "node_modules" / name, workspace / "node_modules" / name)
  # An entirely valid parent installation and working directory must be ignored.
  (tmp_path / "node_modules").symlink_to(ROOT / "node_modules", target_is_directory=True)
  monkeypatch.chdir(ROOT)
  monkeypatch.setenv("TEXSYS_ELK_ROOT", str(ROOT / "node_modules/elkjs"))
  return workspace


def test_complete_private_snapshot_ignores_bogus_host_and_cache(isolated, tmp_path, monkeypatch):
  monkeypatch.setenv("TEXSYS_ELK_ROOT", str(tmp_path / "absent"))
  monkeypatch.setenv("NODE_PATH", str(tmp_path / "wrong"))
  (isolated / "build/.graphics-cache").mkdir(parents=True)
  (isolated / "build/.graphics-cache/server.cjs").write_text("untrusted")
  work = tmp_path / "job"
  work.mkdir()
  backend = graphics._stage(work)
  assert backend["version"] == "0.10.2"
  assert set(backend["packages"]) == {"react", "react-dom", "scheduler"}
  bundle = isolated / "node_modules/elkjs/lib/elk.bundled.js"
  assert elk.resolve_backend() == bundle.parents[1]
  assert (work / "elk.bundled.js").read_bytes() == bundle.read_bytes()
  assert not (work / "server.cjs").exists()
  assert not any("studio/i18n" in p.read_text() for p in (work / "assets").glob("*.ts*"))
  original = (work / "node_modules/react/index.js").read_bytes()
  (isolated / "node_modules/react/index.js").write_text("changed after verification")
  assert (work / "node_modules/react/index.js").read_bytes() == original


@pytest.mark.parametrize("package", ["elkjs", "react", "react-dom", "scheduler"])
@pytest.mark.parametrize("issue", ["absent", "version", "tamper", "link"])
def test_missing_or_altered_member_never_falls_back(isolated, tmp_path, package, issue):
  root = isolated / "node_modules" / package
  file = root / ("lib/elk.bundled.js" if package == "elkjs" else "index.js")
  if issue == "version":
    meta = root / "package.json"
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "version": "0.0.0"}))
  elif issue == "absent":
    shutil.rmtree(root)
  elif issue == "link":
    file.unlink()
    file.symlink_to(ROOT / file.relative_to(isolated))
  else:
    file.write_bytes(file.read_bytes() + b"\n/* same version, changed bytes */\n")
  (tmp_path / "job").mkdir()
  with pytest.raises(elk.BackendUnavailable):
    graphics._stage(tmp_path / "job")


def test_cannot_mix_separate_workspaces(isolated, tmp_path, monkeypatch):
  monkeypatch.setattr(elk, "__file__", str(ROOT / "packages/diagram/src/texsys_diagram/elk.py"))
  with pytest.raises(elk.BackendUnavailable, match="different workspaces"):
    graphics._stage(tmp_path / "job")


def test_no_non_bun_runtime(monkeypatch):
  monkeypatch.setattr(graphics.shutil, "which", lambda name: None if name == "bun" else "unlocked")
  with pytest.raises(elk.BackendUnavailable, match="Bun is required"):
    graphics._invoke("prepare", {})
