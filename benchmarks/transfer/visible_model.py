"""Run a presentation control over already sealed tasks. Only the API observation changes."""

from __future__ import annotations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import sys
import shutil

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "src")]
import observation as active  # noqa:E402
import program  # noqa:E402
from program import base  # noqa:E402


def seal(path):
  return base.digest(Path(path).read_bytes())


def binding(task):
  path = task / "environment/public/record.json"
  word = task / "instruction.md"
  record, body = active.view(json.loads(path.read_bytes()), word.read_text(), task.name)
  return (
    record,
    body,
    dict(observation=active.fingerprint([record, body]), source_record=seal(path), source_instruction=seal(word)),
  )


def run_task(original, out, model, proof, image):
  record, body, link = binding(original)
  verify = base.verify
  with TemporaryDirectory() as tmp:
    task = Path(tmp) / original.name
    public = task / "environment/public"
    base.write(public / "record.json", record)
    (task / "instruction.md").write_text(body)
    if image:
      # program.solve cross-checks the returned object outside the sandbox.
      # No contract, test, task path or file is passed to the model or interpreter.
      (task / "tests").mkdir()
      shutil.copyfile(original / "tests/contract.json", task / "tests/contract.json")

    def evaluate(source, path):
      active.check(source == public, "Unrecognized feedback source")
      feedback, outcome = verify(original / "environment/public", path)
      base.write(path / "authoritative.json", feedback)
      return active.normalize_feedback(feedback), outcome

    with patch.object(base, "verify", evaluate), patch.object(program, "judge", proof.calculate):
      row = program.solve(task, out, model, image) if image else base.attempt(task, out, model)
    active.check("interruption" not in row and binding(original)[2] == link, "Execution halted or materials changed")
    active.prompt_chain(model, program.POLICY if image else base.PROTOCOL, record, body, out, row)
    return dict(**row, **link)


def code_pins(proof):
  return {
    Path(f).name: seal(f)
    for f in (
      proof.__file__,
      __file__,
      program.__file__,
      base.__file__,
      active.__file__,
      HERE / "compute/Containerfile",
    )
  }


def run(source, out, model, proof, *, reverse=False):
  queue = sorted((source / "tasks").iterdir(), reverse=reverse)
  active.check(queue and len({binding(t)[2]["observation"] for t in queue}) == len(queue), "Empty or repeated exercise")
  picture = program.runtime()
  out.mkdir(parents=True)
  report = dict(
    format="texsys.paired.observation/1",
    manifest=seal(source / "dataset.toml"),
    image=picture,
    scripts=code_pins(proof),
    model=model,
    temperature=0,
    max_tokens=3072,
    max_turns=3,
    reverse=reverse,
    results={},
  )
  for action, img in (("direct", None), ("program", picture)):
    for task in queue:
      rows = report["results"].setdefault(action, {})
      row = run_task(task, out / action, model, proof, img)
      rows[task.name] = row
      base.write(out / "run.json", report)
      active.check(
        seal(source / "dataset.toml") == report["manifest"] and code_pins(proof) == report["scripts"],
        "Experiment changed",
      )
