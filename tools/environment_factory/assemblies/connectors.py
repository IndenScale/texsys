"""Injective adapter for named hardware port references on both sides of a dossier."""

from __future__ import annotations
from dataclasses import dataclass, replace
import re

from association import PROFILE, port
from intake import encode, digest
from texsys.environments.contracts import Outside, require
from texsys.strict_json import loads
from texsys.evidence import canonical_json_digest as fingerprint


def symbol(value):
  try:
    return port(value)
  except Outside:
    if type(value) is not str or not 2 <= len(value) <= 48:
      return None
    if re.fullmatch(r"0[0-9]{1,47}", value):
      return value
    if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_/:-]*[a-zA-Z0-9]", value) and re.search(r"[0-9]", value):
      return value
    return None


def table(keys):
  digits = {s for s in keys if type(s) is int}
  labels = sorted(x for x in keys if type(x) is str)
  require(len(digits) + len(labels) <= 1000001, "adapter_capacity")
  vacant = (n for n in range(1000000, -1, -1) if n not in digits)
  return {label: next(vacant) for label in labels}


def positions(doc, vocab):
  if not isinstance(doc, dict):
    return
  obj = vocab["equipment"]
  source = vocab["source"]
  if doc.get(obj["role"]) == obj["kind"]:
    slots = doc.get(obj["network"])
    if isinstance(slots, list):
      for slot in slots:
        k = vocab["connection"]["outlet"]
        if isinstance(slot, dict) and k in slot:
          yield slot, k, False
  if doc.get(source["role"]) == source["kind"]:
    pins = doc.get(source["loads"])
    if isinstance(pins, dict):
      for label in list(pins):
        yield pins, label, True


@dataclass(frozen=True)
class Projection:
  """Logical bytes read by the previous parser. Provenance always identifies the original file."""

  original: object
  content: bytes

  @property
  def seal(self):
    return self.original.seal

  @property
  def size(self):
    return max(self.original.size, len(self.content))

  def read(self):
    self.original.read()
    return self.content


def parse(unit):
  if unit.log or unit.source.size > 4 * 1024**2:
    return None
  try:
    return loads(unit.source.read().decode("utf-8-sig"))
  except (UnicodeError, ValueError, RecursionError):
    return None


def project(units, vocab=PROFILE):
  keys = set()
  total = 0
  for unit in units.values():
    for pool, k, reverse in positions(parse(unit), vocab):
      total += 1
      require(total <= 2000000, "too_many_ports")
      sig = symbol(k if reverse else pool[k])
      if sig is not None:
        keys.add(sig)
  mapping = table(keys)
  effects = {}
  out = dict(units)
  marks = 0
  if mapping:
    for i, unit in units.items():
      doc = parse(unit)
      writes = 0
      for pool, k, reverse in positions(doc, vocab):
        sig = symbol(k if reverse else pool[k])
        if sig not in mapping:
          continue
        if reverse:
          new = str(mapping[sig])
          require(new not in pool, "port_alias")
          pool[new] = pool.pop(k)
        else:
          pool[k] = mapping[sig]
        writes += 1
      marks += writes
      if writes:
        raw = encode(doc)
        out[i] = replace(unit, source=Projection(unit.source, raw))
        effects[unit.source.seal] = digest(raw)
  return out, dict(
    total=total,
    symbols=len(mapping),
    edits=marks,
    files=len(effects),
    transformation=fingerprint(mapping),
    adapted=fingerprint(effects),
  )
