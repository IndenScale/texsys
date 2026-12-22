"""Bind pinned, independently decoded configuration trees to the original document set."""

from __future__ import annotations

from pathlib import Path
from math import gcd
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "time_series")]
import series_paths as local  # noqa:E402
from series_paths import check, require, load, file_sha, digest, fingerprint  # noqa:E402
from texsys.strict_json import loads  # noqa:E402
import material_sets as grouped  # noqa:E402
import source_batch  # noqa:E402
import correspondence  # noqa:E402
import readers  # noqa:E402


def compress(keys, dimensions):
  full = [[[a, b, 2 * x + w, 2 * y + h, 2 * w, 2 * h] for a, b, x, y, w, h in row] for row in keys]
  unit = 2 * correspondence.UNIT
  step = gcd(unit // 8, *(c for line in full for v in line for c in v[2:]))
  return dict(
    variants=[[[r, c, x // step, y // step, w // step, h // step] for r, c, x, y, w, h in line] for line in full],
    ticks_per_u=unit // step,
    matrix=dimensions,
  )


def address(source):
  return "p-" + source["token"][:24] + ".json"


class Collection:
  def __init__(self, driver, root, stamp):
    self.driver = driver
    self.root = root
    self.pin = stamp
    path = root / "pool.json"
    check(stamp and file_sha(path) == stamp, "Unsealed membership")
    doc = load(path, max_bytes=128 << 20)
    check(doc["format"] == "texsys.dual.cohort/1", "Wrong membership")
    self.groups = doc["groups"]
    self.members = doc["members"]
    self.versions = doc["sources"]
    for k in ("via", "qmk"):
      name = root / "catalog" / (k + ".json")
      check(file_sha(name) == doc["sources"][k], "Projection index changed")
      registry = load(name)
      check(set(registry["entries"]) == set(self.members[k]), "Incomplete catalog")
      for p, d in registry["entries"].items():
        check(all(self.members[k][p][a] == v for a, v in d.items()), "Changed material mapping")
    by_key = {}
    for name, item in self.members["qmk"].items():
      if item["key"] is not None:
        by_key.setdefault(item["key"], []).append(name)
    check(
      len(self.groups) == len(self.members["via"])
      and {a["layout"] for a in self.groups.values()} == self.members["via"].keys(),
      "Missing VIA group",
    )
    self.lookup = {}
    for group, row in self.groups.items():
      subject = self.members["via"][row["layout"]]
      check(row["firmware"] == sorted(by_key.get(subject["key"], [])), "Omitted firmware candidate")
      ref = address(subject)
      check(ref not in self.lookup, "Layout collision")
      self.lookup[ref] = group

  def __getattr__(self, k):
    return getattr(self.driver, k)

  def dependencies(self):
    objects = (Path(__file__), Path(correspondence.__file__), Path(grouped.__file__), Path(local.__file__))
    return dict(
      projections=self.versions,
      registry=self.pin,
      bindings={str(p.relative_to(local.ROOT)): file_sha(p) for p in objects},
      adapter=self.driver.dependencies(),
    )

  def extract_set(self, documents):
    names = {d.key: d for d in documents}
    require(len(names) == len(documents), "duplicate_material")
    keys = names.keys() & self.lookup.keys()
    require(len(keys) == 1, "layout_required")
    group = self.lookup[next(iter(keys))]
    row = self.groups[group]
    linked = [("via", row["layout"])] + [("qmk", p) for p in row["firmware"]]
    expected = {address(self.members[k][p]) for k, p in linked}
    require(len(expected) == len(linked) and expected == names.keys(), "configuration_group_changed")
    entries = []
    joins = []
    for kind, path in linked:
      record = self.members[kind][path]
      doc = names[address(record)]
      require(doc.seal == record["raw"], "original_changed")
      raw = doc.read(16 << 20)
      key = record["token"]
      check(key == digest((kind + "/" + path).encode())[7:], "Source path changed")
      decoded = self.root / "catalog" / kind / (key + ".json")
      check(file_sha(decoded) == record["view"], "Unbound computed view")
      content = decoded.read_bytes()
      check(digest(content) == record["view"], "Projection changed during read")
      v = loads(content.decode("utf-8"))
      check(v["key"] == record["key"], "Unregistered address")
      if kind == "via" and v["key"] is not None:
        obj = loads(raw.decode("utf-8"))
        check(v["key"] == readers.address(dict(vid=obj["vendorId"], pid=obj["productId"])), "Different layout identity")
      if kind == "qmk" and v["key"] is not None:
        check(v["key"] == readers.address(v["metadata"]["usb"]), "Different firmware identity")
      entries.append(v)
      joins.append(dict(medium=kind, raw=record["raw"], projection=record["view"], slot=key))
    audit, keys = correspondence.reconcile(entries[0], entries[1:])
    audit.update(links=joins, record=group)
    if not keys:
      return audit, []
    facts = compress(keys, audit["dimensions"])
    audit.update(coordinates=fingerprint(facts), sites=sum(map(len, keys)))
    return audit, [("aligned", dict(facts=facts, evidence=fingerprint(audit)))]


def observation(raw):
  entry = loads(raw.decode("utf-8"))
  body = entry["body"]
  check(
    entry["format"] == source_batch.FORMAT and entry["member"] == "aligned" and entry["dependency"] == body["evidence"],
    "Unbound observation",
  )
  return body["facts"], dict(
    source=digest(raw),
    facts=fingerprint(body["facts"]),
    membership=entry["source"],
    group=entry["member"],
    method=entry["engine"],
    evidence=entry["dependency"],
  )


def order(code, rule, source, ticket, choices, engine, proof, judge, kind):
  profile = local.qualified.bind(rule, source, engine)
  cert = local.qualified.certificate(profile, ticket, proof)
  grades = {}
  controls = {}
  for k, v in choices.items():
    hard, grade = judge(profile, cert, v)
    target = (
      "pass"
      if k in ("reference", "alternative", "permutation")
      else "indeterminate"
      if k in ("absent", "missing")
      else "error"
      if k == "invalid"
      else "fail"
    )
    check(
      hard["status"] == target and grade["rewards"]["at_bound"] == int(k in ("reference", "permutation")),
      "Control failed " + k,
    )
    controls[k] = {j: hard[j] for j in ("candidate", "digest", "status", "metrics", "reward")}
    grades[k] = grade
  return dict(
    name=code.lower() + "-" + kind,
    record=local.delivery.record(profile, "keyboard", code, "Assembly acceptance " + code, choices["initial"]),
    profile=profile,
    certificate=cert,
    choices=choices,
    controls=controls,
    grades=grades,
  )
