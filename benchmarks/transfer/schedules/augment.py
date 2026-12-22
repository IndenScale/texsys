"""Combine independent statement families, reject contradictions and measure only the incremental obligations."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import trials  # noqa:E402
import read_clauses as supplement  # noqa:E402
from study_inputs import (  # noqa:E402
  cluster,
  routing,
  verified,
  coverage,
  name_links,
  fingerprint,
  check,
  read,
  seal,
  file_sha,
  STUDIES,
)

LEGACY = "sha256:e1d791815e802ec9c4c9e0366b0859f071f2756fb0d3aeabd77fea5982a2552d"
SENSOR = "sha256:2cc3d1e86bd10c61d57268733e53e866e7923d0bf93ad40b25a065df7012e8d8"
SEEN = {
  "dev": "sha256:a35674d80ef7b7bb50c7ae75905fbe088cfffe2046204427953759fe791c3b50",
  "first": "sha256:70252bb6aafe78b78bf0cf3eb291363d8d85fe26f3d6cd175828ad3e9b3283ce",
}
STAGES = ("dev", "second")


def reader():
  config = supplement.method()
  check(supplement.digest(supplement.encode(config)) == SENSOR, "Changed supplementary reader")
  return config


def identity(entry):
  scope = entry["scope"]
  return (tuple([scope[0], *scope[2:]] if scope[0] == "facility" else scope), fingerprint(entry["fact"]))


def join(k, meta, prior, extra):
  check(meta["source"] == prior["source"] == extra["source"], "Unpaired readings")
  base, _ = routing.select(meta["group"], prior)
  previous = {identity(e) for e in base}
  candidates = prior.get("candidates", []) + extra.get("candidates", [])
  row = dict(prior, candidates=candidates)
  if extra["status"] == "pass":
    row.update(status="pass", reason=None)
  methods = fingerprint([trials.compiler.SENSOR, SENSOR])
  assets, claims, blocked = routing.route(k, meta, row, methods, routing.path_pin())
  if meta["canonical"] != k:
    check(not claims and all(not v for v in assets.values()), "Alias became a separate design")
    return assets, {}, dict(alias=True, previous=0, retained=0, withheld=blocked, lost=[])
  gained = {tag: item for tag, item in claims.items() if identity(item) not in previous}
  now = {identity(v) for v in claims.values()}
  check(len(claims) == len(now), "Duplicate obligation")
  lost = [v for v in base if identity(v) not in now]
  for name, materials in assets.items():
    assets[name] = {tag: value for tag, value in materials.items() if tag in gained}
  stats = dict(alias=False, previous=len(previous), retained=len(previous & now), withheld=blocked, lost=lost)
  return assets, gained, stats


def parts(phase, second):
  if phase == "dev":
    check(not second, "Unexpected holdout")
    return SEEN
  check(phase == "second" and second, "Unsealed holdout")
  return {"second": second}


def prepare(w, phase, second):
  home = w.parent / "pages34"
  config = reader()
  sources = {}
  devices = {}
  groups = {name: {} for name in STUDIES}
  history = {}
  comparisons = {}
  for part, pin in parts(phase, second).items():
    path = home / "cp2" / (part + ".json")
    check(file_sha(path) == pin, "Supplementary data changed")
    obs = read(path)
    check(
      obs["phase"] == part and obs["engine"] == SENSOR and obs["method"] == config,
      "Supplementary configuration changed",
    )
    baseline, registration = verified(home, part, obs["previous"])
    check(baseline["records"].keys() == obs["records"].keys(), "Input missing")
    check(
      sources.keys().isdisjoint(registration["records"]) and devices.keys().isdisjoint(registration["devices"]),
      "Split collision",
    )
    devices.update(registration["devices"])
    history[part] = dict(old=obs["previous"], new=pin)
    for k, meta in registration["records"].items():
      if meta["source"]:
        f = supplement.capture.file(home, part, k, meta)
        check(not f.is_symlink() and file_sha(f) == meta["source"], "Changed source media")
      old = baseline["records"][k]
      new = obs["records"][k]
      items, gain, stats = join(k, meta, old, new)
      comparisons[k] = dict(part=part, old=old["status"], extra=new["status"], added=len(gain), **stats)
      for name, materials in items.items():
        check(groups[name].keys().isdisjoint(materials), "Witness collision")
        groups[name].update(materials)
      sources[k] = dict(
        part=part,
        group=meta["group"],
        identity=meta["identity"],
        pages=meta.get("pages", []),
        source=meta["source"],
        canonical=meta["canonical"],
        previous=len(meta["incumbent"]["tasks"]),
        duty_read=meta["duty"]["status"] == "pass",
        transfer=meta["receipt"],
        state=new["status"],
        reason=new["reason"],
        claims=gain,
      )
  facts = dict(
    format="texsys.supplement.delta/1",
    phase=phase,
    previous=LEGACY,
    sensor=SENSOR,
    method=file_sha(Path(__file__)),
    routing=routing.path_pin(),
    parents=history,
    records=comparisons,
  )
  return groups, sources, devices, facts


def quantify(sources, entries, comparisons):
  out = {}
  for part, group in sorted({(v["part"], v["group"]) for v in sources.values()}):
    keys = {k for k, v in sources.items() if v["part"] == part and v["group"] == group}
    new = {k for k in keys if any(entries.get(t, {}).get("task") for t in sources[k]["claims"])}
    old = {k for k in keys if comparisons[k]["previous"]}
    retained = {k for k in keys if comparisons[k]["retained"]}

    def ids(s):
      return {sources[k]["identity"] for k in s}

    out[part + "/" + group] = dict(
      attempts=len(keys),
      received=sum(bool(sources[k]["source"]) for k in keys),
      canonical=sum(sources[k]["canonical"] == k for k in keys),
      any_previous=len(old),
      previous_kept=len(retained),
      dropped=sum(len(comparisons[k]["lost"]) for k in keys),
      additional_witnesses=sum(len(sources[k]["claims"]) for k in keys),
      supplement_issued=len(new),
      new_sources=len(new - old),
      new_identities=len(ids(new) - ids(old)),
      blocked=dict(Counter(x["reason"] for k in keys for x in comparisons[k]["withheld"])),
      transfer=dict(Counter(sources[k]["transfer"] for k in keys if not sources[k]["source"])),
      reading=dict(Counter(sources[k]["reason"] for k in keys if sources[k]["source"] and sources[k]["reason"])),
    )
  return out


def bind(w, phase, name, second):
  plan = trials.control(w.parent / "pages34", LEGACY)["studies"][name]
  groups, sources, devices, facts = prepare(w, phase, second)
  g = cluster.Group(STUDIES[name], groups[name], w / "release" / name / phase, plan["engine"])
  return g, sources, devices, facts


def release(w, phase, name, second, policy, pin=None):
  t = monotonic()
  base = w / "release" / name
  path = base / (phase + ".json")
  if pin:
    check(file_sha(path) == pin, "Unregistered release")
  g, sources, devices, facts = bind(w, phase, name, second)
  evidence = w / "readings" / (phase + ".json")
  if pin:
    check(read(evidence) == facts, "Changed classification")
    observed = file_sha(evidence)
  else:
    observed = seal(evidence, facts)
  binding = monotonic() - t
  record = g.assemble(not pin)
  entries = record["entries"]
  results = dict(
    format="texsys.supplement.release/1",
    phase=phase,
    name=name,
    policy=policy,
    observed=observed,
    sensor=SENSOR,
    previous=LEGACY,
    method=file_sha(Path(__file__)),
    routing=routing.path_pin(),
    group=record,
    coverage=coverage(sources, entries),
    contrast=quantify(sources, entries, facts["records"]),
    inputs=sources,
    catalogue=name_links(w, sources, devices, entries) if name == "dualfeed" else None,
  )
  if pin:
    check(fingerprint(read(path)) == fingerprint(results), "Changed portfolio")
    return g, record
  stamp = seal(path, results)
  clock = base / (phase + "-timing.json")
  if not clock.exists():
    seal(clock, dict(receipt=stamp, binding_s=round(binding, 5), total_s=round(monotonic() - t, 5)))
  print(stamp, name, phase, record["summary"], flush=True)
  return g, record


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("study", choices=STUDIES)
  a = p.parse_args()
  release(a.home.resolve(), "dev", a.study, None, None)
