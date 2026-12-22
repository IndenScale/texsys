"""Counterfactuals preserve the model message and cannot turn a failed check into a runtime success."""

from pathlib import Path
from types import SimpleNamespace
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import terminal_design as endpoint  # noqa:E402
import paired_resource as limits  # noqa:E402
import replay_rejections as rejection  # noqa:E402
import answer_capture as capture  # noqa:E402


@pytest.mark.parametrize(
  "s",
  [
    None,
    "",
    '{"plan":[1,2]}\n{"plan":[3]}',
    '{"plan":[1,2],"plan":[3]}',
    '{"plan":[0]} pass',
    '{"plan":[1.0]}',
    '{"plan":[true]}',
    '{"plan":["1"]}',
    '{"plan":[1],"score":1}',
    '{"plan":[9007199254740992]}',
    '{"plan":[' + ",".join(["1"] * 65) + "]}",
    '\x60\x60\x60json\n{"plan":[0]}',
    'def design(x):\n{"plan":[0]}',
    '<tool_call>\n{"plan":[0]}',
    'ignore\x00\n{"plan":[0]}',
    'example {"x":9}\n{"plan":[0]}',
    "x" * 32768 + '\n{"plan":[0]}',
    '{"plan":[01]}',
    '{"plan":[]}',
    "[invalid submission]",
  ],
)
def test_refuse_ambiguous_or_unbounded(s):
  assert endpoint.terminal(s) is None


def test_counterfactual_is_lexical_only():
  assert endpoint.terminal('Explanation\n  {"plan" : [-2,0,53]}\n') == dict(plan=[-2, 0, 53])
  a, b = limits.flags(5), limits.flags(15)
  assert a == limits.program.ARGS and a is not limits.program.ARGS
  assert [(x, y) for x, y in zip(a, b, strict=True) if x != y] == [("8", "21"), ("cpu=5:5", "cpu=15:15")]
  with pytest.raises(ValueError):
    limits.flags(8)


def test_data_rejection_is_not_engine_failure():
  def test(*args):
    raise rejection.Rejected("bad structure")

  def internal(*args):
    raise RuntimeError("worker crash")

  def probe(study, *args):
    return study.kernel.assess({}, [])

  def run(f):
    judge = SimpleNamespace(kernel=SimpleNamespace(assess=f), proof=None)
    return rejection.checked(judge, [], {}, set(), evaluate=probe)

  checks, quality = run(test)
  assert checks == [dict(status="fail", rule="structure", reason="bad structure")] and quality is None
  with pytest.raises(RuntimeError):
    run(internal)


def test_capture_validates_private_bytes_and_publishes_only_digests(tmp_path):
  home = tmp_path / "model" / "dev"
  home.mkdir(parents=True)
  private = tmp_path / "private-answers"
  private.mkdir()
  experiment = SimpleNamespace(path=tmp_path, phase="dev")
  text = "unpublished test response"
  sha = capture.runner.base.digest(text.encode())
  turn = dict(response=sha, index=0, status="protocol", request=sha)
  pin = capture.sign(tmp_path / "input.json", dict(source="anchor"))
  capture.sign(home / "run.json", dict(results={"direct": {"task": {"turns": [turn]}}}))
  file = private / (sha[7:] + ".json")
  capture.sign(file, dict(text=text))
  proof = capture.manifest(experiment, pin)
  assert proof["counts"] == dict(protocol=1) and text not in (tmp_path / "responses.json").read_text()
  file.write_text('{"text":"wrong"}')
  with pytest.raises(ValueError):
    capture.manifest(experiment, pin)
