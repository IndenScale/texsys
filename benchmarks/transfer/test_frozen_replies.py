from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frozen_replies import bounded_plan, pinned, file_digest  # noqa:E402

VALID = '{"plan":[-1,2,3,[4],[]]}'


@pytest.mark.parametrize(
  "s",
  [
    "",
    None,
    "{}\n" + VALID,
    "import json\n" + VALID,
    "\x60\x60\x60json\n" + VALID,
    "def design(x):\n" + VALID,
    VALID + " ok",
    VALID + "\n" + VALID,
    "<tool_call>\n" + VALID,
    VALID.replace("[4]", "[true]"),
    VALID.replace("[4]", "[[2]]"),
    VALID.replace("[4]", "[1.0]"),
    VALID.replace("[4]", "[01]"),
    VALID.replace("[4]", "[9007199254740992]"),
    VALID.replace("[4]", "[5," + "4," * 511 + "1]"),
    VALID.replace("[4]", "[]," * 31 + "[1]"),
    VALID.replace("}", ',"reward":1}'),
    "x" * 32768 + VALID,
    '{"plan":[-1,2,3]}',
    '{"plan":[-1,2,3,4]}',
  ],
)
def test_bounded(s):
  assert bounded_plan(s, nested=True) is None


def test_plan_is_independent_of_verdict_and_recognizes_only_the_selected_schema():
  assert bounded_plan("One possible plan\n " + VALID + "\n", nested=True) == dict(plan=[-1, 2, 3, [4], []])
  assert bounded_plan(VALID) is None
  assert bounded_plan('{"plan":[1,2,3]}') == dict(plan=[1, 2, 3])
  assert bounded_plan('{"plan":[]}') is None


def test_replacement(tmp_path):
  a = tmp_path / "answer.json"
  a.write_text(VALID)
  b = tmp_path / "link.json"
  b.symlink_to(a)
  pin = file_digest(a)
  assert pinned(a, pin)["plan"][0] == -1
  with pytest.raises(ValueError):
    pinned(b, pin)
  a.write_text("{}")
  with pytest.raises(ValueError):
    pinned(a, pin)
