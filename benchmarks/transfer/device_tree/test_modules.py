"""The scope repair allows siblings under the same source archive and forbids escaping the root."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import west_scope as west  # noqa:E402


@pytest.mark.parametrize(
  "name",
  [
    "/zmk/../tmp/read",
    "/zephyr/foo/../../zmk/x",
    "/different/tree",
    "relative/../dir",
    "/zmk/a/..",
    "/zmk",
    "//zmk/name",
    "/zmk/a\x00b",
  ],
)
def test_bad_alias(name):
  with pytest.raises(ValueError):
    west.dependency(name)


def test_parent_and_conflicting_alias(tmp_path):
  directory = tmp_path / "tree"
  common = tmp_path / "corpus/zmk/common"
  common.mkdir(parents=True)
  shared = common / "layout.dtsi"
  shared.write_bytes(b"synthetic")
  path = "/zmk/board/../common/layout.dtsi"
  actual = "/zmk/common/layout.dtsi"
  assert west.dependency(path) == actual
  doc = dict(status="pass", documents={path: west.file_sha(shared), actual: west.file_sha(shared)})
  assert west.canon(directory, doc)["documents"] == {actual: west.file_sha(shared)}
  doc["documents"][actual] = "not-a-seal"
  with pytest.raises(ValueError, match="Conflicting"):
    west.canon(directory, doc)
  shared.write_bytes(b"changed")
  with pytest.raises(ValueError, match="Unbound"):
    west.canon(directory, doc)


def test_modules_are_checked(tmp_path):
  file = tmp_path / "dts/input.dtsi"
  file.parent.mkdir()
  file.write_text("first")
  first = west.inventory(tmp_path)
  file.write_text("second")
  assert first != west.inventory(tmp_path)
  (tmp_path / "alias.dtsi").symlink_to(file)
  with pytest.raises(ValueError, match="Non-file"):
    west.inventory(tmp_path)
