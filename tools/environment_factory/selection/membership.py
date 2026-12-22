"""Deterministic experiment membership independent of product codes or enumeration order.

Selecting a representative controls which observation gets a model invocation.
It never selects a scoring contract for any other member.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re


def require(ok, message):
  if not ok:
    raise ValueError(message)


def fingerprint(data):
  return (
    "sha256:"
    + sha256(
      json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()
  )


def valid(value):
  require(isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value), "Missing evidence identity")
  return value


@dataclass(frozen=True)
class Question:
  key: str
  contract: str
  visible: str
  rule: str
  scope: str
  form: str

  def __post_init__(self):
    require(
      isinstance(self.key, str) and self.key and self.key.isprintable() and self.key.strip() == self.key,
      "Invalid task identifier",
    )
    for value in (self.contract, self.visible, self.rule, self.scope, self.form):
      valid(value)

  @property
  def cell(self):
    return fingerprint([self.scope, self.form])

  def order(self):
    return self.visible, self.contract, self.key

  def group(self, mode):
    if mode == "form":
      return self.cell
    if mode == "visible":
      return self.visible
    require(mode == "contract", "Unknown selection axis")
    return self.contract

  @classmethod
  def from_packet(cls, key, engine, packet, form, visible):
    profile = packet["profile"]
    check = profile["digest"]
    payload = {k: v for k, v in profile.items() if k != "digest"}
    require(
      fingerprint(payload) == check == packet["record"]["contract"] == packet["certificate"]["contract"],
      "Detached contract",
    )
    require(
      profile["recipe"]["observed"] == packet["record"]["observed"]
      and profile["recipe"]["study"] == packet["record"]["study"],
      "Public/private disagreement",
    )
    scope = fingerprint([valid(profile["runtime"]), valid(engine["proof"]), engine["scope"]])
    rule = fingerprint(dict(recipe=profile["recipe"], runtime=profile["runtime"]))
    return cls(key, check, visible, rule, scope, form)


class Population:
  def __init__(self, questions):
    self.rows = {}
    visible = {}
    contracts = {}
    for q in questions:
      require(type(q) is Question and q.key not in self.rows, "Duplicate or malformed submission")
      require(
        visible.setdefault(q.visible, (q.rule, q.cell)) == (q.rule, q.cell),
        "Same visible input has different grading obligations",
      )
      require(
        contracts.setdefault(q.contract, (q.visible, q.rule, q.cell)) == (q.visible, q.rule, q.cell),
        "Contract paired with multiple observations",
      )
      self.rows[q.key] = q
    self.forms = frozenset(q.cell for q in self.rows.values())
    self.observations = frozenset(visible)
    self.contracts = frozenset(contracts)

  def join(self, *others):
    return Population(q for source in (self, *others) for q in source.rows.values())

  def choose(self, mode="form"):
    require(mode in {"contract", "visible", "form"}, "Unknown selection axis")
    reps = {}
    for q in self.rows.values():
      group = q.group(mode)
      if group not in reps or q.order() < reps[group].order():
        reps[group] = q
    return {k: reps[k] for k in sorted(reps)}

  def assignments(self, mode):
    reps = self.choose(mode)
    return {k: reps[q.group(mode)].key for k, q in sorted(self.rows.items())}

  def describe(self):
    return dict(
      members=len(self.rows), contracts=len(self.contracts), observations=len(self.observations), forms=len(self.forms)
    )

  def visible_set(self, mode="form"):
    return {k: q.visible for k, q in self.choose(mode).items()}

  def classify(self, history):
    # Inspect all previous observations, including those that were not representatives.
    self.join(history)

    def status(q):
      if q.visible in history.observations:
        return "identical"
      if q.cell in history.forms:
        return "known_form"
      return "new_form"

    return {k: status(q) for k, q in self.rows.items()}

  def unseen(self, history, axis):
    flags = self.classify(history)
    require(axis in {"form", "visible"}, "Unknown novelty axis")
    excluded = {"identical"} if axis == "visible" else {"identical", "known_form"}
    return Population(q for k, q in self.rows.items() if flags[k] not in excluded)

  def allocate(self, mode, experiment):
    valid(experiment)
    rows = {k: vars(v) for k, v in sorted(self.rows.items())}
    choices = self.assignments(mode)
    body = dict(
      version="texsys.dispatch/1",
      policy=experiment,
      mode=mode,
      inputs=fingerprint(rows),
      roster=self.describe(),
      chosen=choices,
      views=self.visible_set(mode),
    )
    return dict(**body, stamp=fingerprint(body))

  def verify(self, entry, mode, experiment):
    require(self.allocate(mode, experiment) == entry, "Selection membership or policy changed")
    return self.choose(mode)


def match(old, new, *, original, current):
  """Pair observations under identical experimental settings, retaining both task identities."""
  require(valid(original) == valid(current), "Different run policy")
  a = old.choose("visible")
  b = new.choose("visible")
  for key in a.keys() & b.keys():
    require(a[key].rule == b[key].rule and a[key].cell == b[key].cell, "Changed criteria on a matched observation")
  return dict(
    links={a[v].key: b[v].key for v in sorted(a.keys() & b.keys())},
    withdrawn=sorted(a[k].key for k in a.keys() - b.keys()),
    added=sorted(b[k].key for k in b.keys() - a.keys()),
  )
