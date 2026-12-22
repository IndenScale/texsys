"""Derive an engineering-only observation and audit the exact bytes of prior model requests.

Public records and signed verdicts stay untouched. This module has no access to a
solution, source folder, or private test contract. Equivalence concerns model
observations, never interchangeability of grading evidence.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import json
import re


def check(ok, reason):
  if not ok:
    raise ValueError(reason)


def encode(item):
  return json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(item):
  return "sha256:" + sha256(encode(item).encode()).hexdigest()


def view(record, instruction, name):
  required = "code contract domain format initial kind observed origin resources study subject".split()
  check(set(record) == set(required) and record["format"] == "texsys.transfer.public/1", "Unknown visible fields")
  code = record["code"]
  check(isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{8,48}", code), "Unknown catalogue id")
  header, _, body = instruction.partition("\n")
  check(header == "# " + name and body.strip() and name.startswith(code.lower() + "-"), "Not a generated title")
  check(record["subject"].endswith(" " + code) and record["subject"].count(code) == 1, "Unbound title")
  check(
    re.fullmatch("sha256:[0-9a-f]{64}", record["contract"])
    and re.fullmatch("urn:sha256:[0-9a-f]{64}", record["origin"]),
    "Unbound evidence",
  )
  facts = {k: v for k, v in record.items() if k not in ("code", "contract", "origin", "subject", "format")}
  facts["format"] = "texsys.transfer.observation/1"
  facts["subject"] = record["subject"].removesuffix(" " + code)
  check(
    bool(facts["subject"])
    and not any(x in body + encode(facts) for x in [code, name, record["origin"], record["contract"]]),
    "An identifier affects the instruction or data",
  )
  return facts, "# " + facts["subject"] + "\n" + body


def normalize_feedback(feedback):
  if "invalid_action" in feedback:
    check(set(feedback) == {"invalid_action"}, "Ambiguous interface feedback")
    return feedback
  check(re.fullmatch("sha256:[0-9a-f]{64}", feedback["digest"]), "Missing decision id")
  return {k: v for k, v in feedback.items() if k != "digest"}


def prompt_chain(model, protocol, record, instruction, run: Path, entry):
  messages = [dict(role="system", content=protocol), dict(role="user", content=instruction + "\n" + encode(record))]
  current = record["initial"]
  rows = []
  for i, t in enumerate(entry["turns"], 1):
    part = run / entry["task"] / str(i)
    request = dict(
      model=model,
      messages=messages,
      temperature=0,
      max_tokens=3072,
      chat_template_kwargs={"enable_thinking": False},
      stream=False,
    )
    check(
      t["model"] == model and t["request"] == fingerprint(request) and i == t["index"],
      "Recorded inference input differs",
    )
    feedback = json.loads((part / "feedback.json").read_bytes())
    if t["status"] == "protocol":
      response = "[invalid submission]"
      check(feedback == dict(invalid_action=t["error"]), "Feedback differs")
    else:
      response = encode(json.loads((part / "action.json").read_bytes()))
      current = json.loads((part / "design.json").read_bytes())
      check(t["candidate"] == fingerprint(current), "Different next-turn design")
    rows.append({k: v for k, v in t.items() if k != "seconds"})
    messages.extend(
      [
        dict(role="assistant", content=response),
        dict(role="user", content=encode(dict(current=current, feedback=feedback, submissions_left=3 - i))),
      ]
    )
  return rows
