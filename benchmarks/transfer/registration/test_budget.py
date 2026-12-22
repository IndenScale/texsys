from pathlib import Path
from unittest.mock import patch
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from resource_replay import reader, scope  # noqa:E402


def test_only_change_outer_budget():
  original = ["podman", "--timeout", "150", "--network", "none", "image"]
  with patch.object(reader.bridge, "command", return_value=original.copy()):
    revised = reader.command(None, None)
  assert revised[:2] == original[:2] and revised[3:] == original[3:]
  assert reader.DEADLINE > int(revised[2]) > 340


def test_limited_view_never_proves_endpoints(tmp_path):
  for row, expected in [
    ({"status": "error"}, "not_available"),
    ({"status": "pass", "export": {"code": 124}}, "timeout"),
    ({"status": "pass", "export": {"code": 0}}, "unsupported_exchange"),
    ({"status": "pass", "export": {"code": 0}, "ipc": {"revision": "C"}}, "read"),
  ]:
    assert reader.exchange(row) == expected
  assert scope(tmp_path, dict(status="error", reason="native_worker"))["status"] == "error"
  (tmp_path / "positions.csv").write_bytes(b"leftover")
  assert scope(tmp_path, dict(status="pass"))["status"] == "indeterminate"


def test_reject_stale_view_before_reusing_cache(tmp_path):
  src = tmp_path / "artifact"
  src.write_bytes(b"initial")
  token = reader.file_sha(src)
  src.write_bytes(b"changed")
  with pytest.raises(ValueError):
    reader.acquire(tmp_path, token, src, "test")
