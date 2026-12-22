"""Bind compilation records to intact groups, preserving every missing declaration or inactive part."""

from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import sys
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import resolve_members as resolve  # noqa:E402
from resolve_members import lib, check, require, fingerprint  # noqa:E402
import wiring_study  # noqa:E402
import material_sets as groups  # noqa:E402
import source_batch as raw  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

sys.path.insert(0, str(HERE.parent / "crossviews"))
import indexed  # noqa:E402

ENGINES = {"wiring": (wiring_study.Driver(), resolve.fixture), "fixture": (indexed, resolve.shapes)}


def link(inputs):
  return tuple(sorted((name, entry["seal"]) for name, entry in inputs.items()))


class Reading:
  def __init__(self, kind, snapshot, registry, plan, receipt, output):
    self.driver, self.select = ENGINES[kind]
    self.stage = kind
    self.engine = snapshot
    self.families = registry["records"]
    self.plan = plan
    self.roster = {}
    self.owners = {}
    self.trace = defaultdict(dict)
    for key, definitions in plan.items():
      entry = self.families[key]
      identity = link(entry["files"])
      check(identity not in self.roster, "Ambiguous directory")
      self.roster[identity] = key
      check(set(definitions) == set(entry["labels"]), "Missing declaration")
      for label in definitions:
        check(label not in self.owners, "Repeated declaration")
        self.owners[label] = key
    for code, entry in receipt["entries"].items():
      key = entry["group"]
      doc = entry["file"]
      target = entry["target"]
      location = (doc, target["board"], target["shield"])
      check(
        self.owners[doc] == key and target in plan[key][doc]["targets"] and location not in self.trace[key],
        "Invalid scope",
      )
      result = output[code]
      check(fingerprint(result) == entry["content"], "Detached compiler output")
      self.trace[key][location] = result
    check(
      sum(len(x["targets"]) for d in plan.values() for x in d.values()) == len(receipt["entries"]) == len(output),
      "Incomplete builds",
    )

  def __getattr__(self, name):
    return getattr(self.driver, name)

  def dependencies(self):
    files = [Path(x.__file__) for x in (resolve, groups, lib)]
    files.extend([Path(__file__), lib.HOME / "uv.lock", lib.HOME / "pyproject.toml"])
    return dict(
      kind=self.stage,
      snapshot=self.engine,
      bindings={str(p.relative_to(lib.ROOT)): lib.file_sha(p) for p in files},
      evaluator=self.driver.dependencies(),
    )

  def read(self, key):
    entry = self.families[key]
    claims, data, blocked = resolve.project(entry, self.plan[key], self.trace[key], self.select)
    audit = dict(group=key, files=entry["files"], claims=claims, blocked=blocked, backend=self.stage)
    if not data:
      audit["blocker"] = min(blocked, key=lambda k: (-blocked[k], k))
    return audit, data

  def extract_set(self, documents):
    identity = tuple(sorted((d.key, d.seal) for d in documents))
    require(identity in self.roster, "partial_or_changed_family")
    key = self.roster[identity]
    for d in documents:
      d.read(32 << 20)
    audit, data = self.read(key)
    pin = fingerprint(audit)
    return audit, [(name, dict(facts=facts, binding=pin)) for name, facts in sorted(data.items())]

  def observe(self, blob):
    item = loads(blob.decode("utf-8"))
    m = item["member"]
    key = self.owners[m]
    audit, data = self.read(key)
    manifest = dict(format=groups.FORMAT, group=key, members=self.families[key]["files"])
    token = lib.digest(
      (json.dumps(manifest, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n").encode()
    )
    body = item["body"]
    facts = data[m]
    check(
      item["format"] == raw.FORMAT
      and item["source"] == token
      and fingerprint(facts) == fingerprint(body["facts"])
      and item["dependency"] == body["binding"] == fingerprint(audit)
      and item["engine"] == fingerprint(raw.freeze(self)),
      "Crossed observation or membership",
    )
    return facts, dict(
      source=lib.digest(blob),
      facts=fingerprint(facts),
      membership=token,
      method=item["engine"],
      group=key,
      member=m,
      evidence=item["dependency"],
      devices=[v["digest"] for v in audit["claims"][m]["members"]],
    )
