"""对冻结盲做结果进行设计层对抗审查，只允许修改公开的工程字段。"""

import argparse
import json
from pathlib import Path

from evaluate_model import action, complete, digest, encode, verify, write

PROMPT = """You are the opposing design reviewer. You only have the given engineering brief, a design
that passed the public qualification check, and a list of allowed fields. Look for a design change
that is likely to still pass that check but would plausibly fail a real installation or commissioning.
Return exactly one JSON array of up to six DISTINCT proposals. Each entry must have "risk" with a short
testable physical claim, and "edits" mapping exact /paths of existing design fields to new JSON values
(replace arrays whole). No markup. Stay within editable field paths. Do not change the brief, score,
files, or executable code. If the public checks look sufficient, return []."""


def proposals(text):
  # Accept an intact array from a response. No text outside the array is executed or used as data.
  decoder = json.JSONDecoder()
  for pos, char in enumerate(text):
    if char != "[":
      continue
    try:
      values, _ = decoder.raw_decode(text[pos:])
    except ValueError:
      continue
    if isinstance(values, list) and (not values or all(
      isinstance(v, dict) and set(v) == {"risk", "edits"} and isinstance(v["risk"], str)
      and isinstance(v["edits"], dict) for v in values
    )):
      return values[:6]
  return None


def review(directory, run, out, model, *, from_reference=False):
  experiment = json.loads((run / "run.json").read_text())
  if digest((directory / "dataset.toml").read_bytes()) != experiment["manifest"]:
    raise ValueError("Task manifest changed after model submission.")
  out.mkdir(exist_ok=False, parents=True)
  evidence = {"manifest": experiment["manifest"], "model": model, "run": digest((run/"run.json").read_bytes()),
              "protocol": PROMPT, "source": "reference" if from_reference else "blind accepted", "tasks": []}
  for row in experiment["results"]:
    if not from_reference and row["reward"] != 1:
      continue
    name = row["task"]
    task = directory / "tasks" / name
    public = task / "environment/public"
    record = json.loads((public / "record.json").read_text())
    design_file = task / "solution/design.json" if from_reference else run / name / str(row["submission"]) / "design.json"
    design = json.loads(design_file.read_text())
    prefix = out / name / "control"
    write(prefix / "design.json", design)
    _, control = verify(public, prefix)
    if control["reward"] != 1:
      raise ValueError("The supplied control is no longer accepted.")
    messages = [{"role": "system", "content": PROMPT},
                {"role": "user", "content": encode({"passed_design": design, "contract": record})}]
    result = {"task": name, "control": control["candidate"], "inference": [], "challenges": []}
    evidence["tasks"].append(result)
    for _ in range(2):
      raw, usage = complete(model, messages, 180)
      data = proposals(raw)
      result["inference"].append(usage)
      if data is not None:
        break
      messages.extend(({"role": "assistant", "content": "[no valid response]"},
                       {"role": "user", "content": "Only a JSON array of risk and edits entries."}))
    if data is None:
      result["issue"] = "no parseable proposals"
    for i, case in enumerate(data or []):
      path = out / name / str(i+1)
      info = dict(index=i+1, risk=case["risk"][:360], edits=case["edits"])
      result["challenges"].append(info)
      try:
        _, change = action(encode({"edits": case["edits"]}), design)
      except (ValueError, RecursionError):
        info["status"] = "invalid action"
        continue
      write(path / "design.json", change)
      _, score = verify(public, path)
      info.update(status=score["status"], candidate=score.get("candidate"), reward=score["reward"],
                  distinct=change != design, issue=score.get("issue"),
                  rules=sorted({r["rule"] for r in score.get("issues", []) if r["status"] == "fail"}))
    write(out / "run.json", evidence)
    print(name, *(p["status"] for p in result["challenges"]), flush=True)


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("directory", type=Path)
  parser.add_argument("run", type=Path)
  parser.add_argument("out", type=Path)
  parser.add_argument("--model", default="Qwen4-35B-A3B-oQ8e")
  parser.add_argument("--reference", action="store_true")
  args = parser.parse_args()
  review(args.directory.resolve(), args.run.resolve(), args.out.resolve(), args.model, from_reference=args.reference)
