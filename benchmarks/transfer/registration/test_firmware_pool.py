from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import firmware_pool as fp  # noqa:E402


def test_nearest_document_and_prior_sibling():
  top = "board/readme.md"
  child = "board/b/readme.md"
  config = ["keyboards/board/" + k + "/keyboard.json" for k in ("a", "b", "c")]
  register = dict(
    projects={"one": [[top]], "two": [[top]]}, excluded={"old": [[child]]}, inventory={top: "a", child: "b"}
  )
  pool = {"u": dict(key="one", phase="first"), "v": dict(key="two", phase="first")}
  assert fp.mapping(register, pool, config) == {
    top: dict(phase="first", source="a", documents=["u", "v"], configurations=[config[0], config[2]])
  }
  pool["u"]["phase"] = "second"
  with pytest.raises(ValueError, match="Cross-phase"):
    fp.mapping(register, pool, config)


def test_identity_and_unknown_splits():
  assert fp.identity(dict(manufacturer=" AbC ", keyboard_name=" Ａ   b")) == ["abc", "a b"]
  assert not fp.identity(dict(manufacturer="unknown", keyboard_name="Ex"))
  assert fp.architecture({})["split"] == "unknown"
  assert fp.architecture({"split": {"enabled": True}})["split"] == "enabled"
  assert fp.architecture({"matrix_pins": {"direct": [1]}})["pins"] == "direct"
