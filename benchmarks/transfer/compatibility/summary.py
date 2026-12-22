"""Reconcile only the signed relation counts. No raw archive, solver or model needed."""

from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent.parent / "evidence/transfer-46"
SEALS = {
  "population": "sha256:2eecb6e7ea701ddc6d5a9bd6b28f891c51bedf444442b665ff42d550ccedefc3",
  "before": "sha256:758263c95536b1028f13be9b6c0b8cbd2d91e551eb8635c6c5cb44cf8ee925d0",
  "scope": "sha256:e590e27733835399482b33c171e9e5b62204f7d83809bda43b05825c503bd979",
  "dev": "sha256:2636ad30d37036469659a3a5022e12f438f57a20bd9620aed143688ffad5bef2",
  "first": "sha256:8e3c2bf4b57f67add987b41391c3a52b8c3018e78ceac1fe45a1677c3c6529ab",
  "second": "sha256:d9829acc5c3132b5f4a6aeea4262a39f24f6d7bf3db25a39fdfc52444855148b",
}


def check(ok):
  if not ok:
    raise ValueError("Broken bay study evidence")


def load(name):
  p = ROOT / (name + ".json")
  b = p.read_bytes()
  check(not p.is_symlink() and "sha256:" + sha256(b).hexdigest() == SEALS[name])
  return json.loads(b)


def collect():
  reg = load("population")
  rows = reg["sources"]
  before = load("before")
  method = load("scope")
  ledger = before["records"]
  check(before["registry"] == method["cohort"] == SEALS["population"] and method["previous"] == SEALS["before"])
  check(
    rows.keys() == ledger.keys()
    and before["policy"] == reg["lock"]["policy"]
    and before["shards"].keys() == reg["shards"].keys()
  )
  check(dict(Counter(r["kind"] for r in rows.values())) == reg["totals"])
  for field in ["component", "sha"]:
    groups = {}
    for r in rows.values():
      check(groups.setdefault(r[field], r["phase"]) == r["phase"])
  totals = defaultdict(Counter)
  rates = defaultdict(Counter)
  active = set()
  permit = None
  tiers = {}
  for phase in ("dev", "first", "second"):
    d = load(phase)
    check(d["permit"] == permit and d["phase"] == phase and d["method"] == SEALS["scope"])
    permit = SEALS[phase]
    check(not d["issued"] and not d["product_release"])
    members = {k: r for k, r in rows.items() if r["phase"] == phase}
    check(d["active"].keys() <= members.keys() and d["failures"].keys() <= members.keys())
    for k, v in d["active"].items():
      check(v["prior"] == bool(ledger[k]["task"]) and v["sha"] == rows[k]["sha"])
      active.add(k)
    for kind, c in d["counts"].items():
      keys = [k for k, r in members.items() if r["kind"] == kind]
      check(len(keys) == c["total"] == c["matched"] + sum(k in d["failures"] for k in keys))
      check(sum(ledger[k]["read"] == "pass" for k in keys) == c["observed"])
      check(sum(bool(ledger[k]["task"]) for k in keys) == c["issued"])
      totals[kind].update(c)
    links = set()
    children = set()
    for e in d["connections"]:
      parent = e["parent"]
      child = e["child"]
      bay = e["witnesses"]
      key = (parent, e["position"], child)
      check(key not in links and parent != child and parent in active and child in active and bay)
      check(rows[child]["kind"] == "module" and all(rows[k]["kind"] == "bay" for k in bay))
      check(len({members[k]["component"] for k in [parent, child, *bay]}) == 1)
      links.add(key)
      children.add(child)
    tiers[phase] = dict(paths=len(links), children=len(children))
    for kind, c in d["coverage"].items():
      check(c["pairs"] == c["slots"] * (d["counts"]["module"]["total"] - int(kind == "module")))
      check(c["pairs"] == sum(c.get(k + "_pairs", 0) for k in ("unspecified", "explicit", "disjoint", "unknown")))
      check(c.get("explicit_pairs", 0) == sum(rows[p]["kind"] == kind for p, _, _ in links))
      rates[kind].update(c)
  check(sum(d["total"] for d in totals.values()) == len(rows))
  return dict(
    totals=dict(totals),
    rates=dict(rates),
    stages=tiers,
    prior_classes=len({v["form"] for v in ledger.values() if v["task"]}),
    components=len({rows[k]["component"] for k in active}),
    issued=0,
  )


if __name__ == "__main__":
  print(json.dumps(collect(), sort_keys=True, ensure_ascii=False))
