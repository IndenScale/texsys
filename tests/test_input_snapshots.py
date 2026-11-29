from pathlib import Path

import pytest

from texsys.project import ProjectError
from texsys.snapshots import STRICT_INPUTS, STUDIO_INPUTS, input_records, summarize_studio_inputs
from texsys.studio.runtime import input_records as studio_input_records


def _project(root: Path) -> Path:
  root.mkdir(parents=True, exist_ok=True)
  (root / "src").mkdir()
  (root / "assets").mkdir()
  (root / "texsys.toml").write_text(
    'schema_version = 1\n[project]\nname = "snapshots"\n'
    '[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n'
  )
  (root / "texsys.lock").write_text("version = 1\n")
  (root / "src/model.json").write_text('{"value": 1}')
  (root / "src/nested").mkdir()
  (root / "src/nested/a.json").write_text("{}")
  (root / "src/.hidden").write_text("included")
  (root / "src/.gitkeep").write_text("")
  return root


def test_build_and_studio_share_dotfile_identity_and_order(tmp_path: Path) -> None:
  _project(tmp_path)
  strict = input_records(tmp_path, "src", "assets")
  studio = studio_input_records(tmp_path)
  assert {item["path"]: item["digest"] for item in strict} == {
    item["path"]: item["digest"] for item in studio
  }
  assert [item["path"] for item in studio] == [
    "src/.hidden", "src/model.json", "src/nested/a.json", "texsys.lock", "texsys.toml"
  ]


def test_summary_cache_tracks_file_identity(tmp_path: Path) -> None:
  _project(tmp_path)
  first, stamps = summarize_studio_inputs(tmp_path, {})
  second, same_stamps = summarize_studio_inputs(tmp_path, stamps)
  assert first == second
  assert same_stamps == stamps
  (tmp_path / "src/model.json").write_text('{"value": 2}')
  third, _ = summarize_studio_inputs(tmp_path, stamps)
  assert third != first


def test_summary_skips_inputs_removed_during_enumeration(tmp_path: Path, monkeypatch) -> None:
  root = _project(tmp_path)
  removed = root / "src/model.json"
  removed.unlink()
  monkeypatch.setattr(
    "texsys.snapshots.build_input_paths",
    lambda *args, **kwargs: iter([root / "texsys.toml", removed]),
  )
  digest, stamps = summarize_studio_inputs(root, {})
  assert digest
  assert removed not in stamps
  assert set(stamps) == {root / "texsys.toml"}


def test_build_rejects_symlinks_while_studio_accepts_internal_target(tmp_path: Path) -> None:
  _project(tmp_path)
  (tmp_path / "src/link.json").symlink_to(tmp_path / "src/model.json")
  with pytest.raises(ProjectError, match="symlinks"):
    input_records(tmp_path, "src", "assets", STRICT_INPUTS)
  assert any(item["path"] == "src/link.json" for item in studio_input_records(tmp_path))


def test_studio_rejects_symlink_escape(tmp_path: Path) -> None:
  root = _project(tmp_path / "project")
  outside = tmp_path / "outside.json"
  outside.write_text("{}")
  (root / "src/link.json").symlink_to(outside)
  with pytest.raises(ProjectError, match="inside the project"):
    input_records(root, "src", "assets", STUDIO_INPUTS)
