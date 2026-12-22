"""No destination-specific mappings or real site identities in the controls."""

from __future__ import annotations
import copy
from itertools import product
import json
from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dossier  # noqa: E402
from association import PROFILE, assemble, power  # noqa: E402
from controls_window import battery, canonical, oracle, witness  # noqa: E402
from material import discover  # noqa: E402
from optimize import solve  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402
from window import bind, current, evaluate, fingerprint, from_file  # noqa: E402


def emit(folder, docs):
  folder.mkdir(parents=True, exist_ok=True)
  for i, doc in enumerate(docs):
    (folder / str(i)).write_text(json.dumps(doc, sort_keys=True))


def sample(weights=None, prefix="case"):
  raw = []
  names = [prefix + str(i) for i in range(6)]
  for i, name in enumerate(names):
    gpu = dict(
      vendor="Maker", model="GP4", memory=10**10, device="x0", power_default_limit=weights[i] if weights else "900 W"
    )
    node = dict(
      type="node",
      uid=name,
      nodeset="cell",
      gpu_devices={"G0": gpu},
      pdu=[dict(uid="branch" + str(i // 2), port=i), dict(uid="count", port=i // 2, kind="wattmetre-only")],
    )
    raw.append(node)
  for i in range(3):
    n = 2 * i
    raw.append(dict(type="pdu", uid="branch" + str(i), ports={str(n): names[n], str(n + 1): dict(uid=names[n + 1])}))
  raw.append(dict(type="pdu", uid="count", ports={str(i): names[2 * i : 2 * i + 2] for i in range(3)}))
  return raw


def process(folder, docs, profile=PROFILE):
  emit(folder, docs)
  return assemble(discover(folder)[0], profile)


def bound(f, p):
  source = dict(origin="urn:test", seal="fixture", extractor="fixed", facts=fingerprint(f), evidence="fixed")
  return bind(f, p, source, witness(f, p))


def test_typed_enclosure(tmp_path):
  stats, groups, (facts, trace) = process(tmp_path, sample())
  assert stats["connections"]["supply_claims"] == stats["connections"]["instrument_claims"] == 6
  assert trace["n_resources"] == 3 and len(trace["members"]) == 6
  assert stats["cohorts"] == {"complete": 1}
  assert groups[0][0] == dict(nodes=6, packages_per_node=1, aggregate_packages=6)
  assert facts["weights"] == [900000] * 6
  assert sorted(sum(facts["exclusive"], [])) == [0, 0, 1, 1, 2, 2]


def test_profiles_only(tmp_path):
  spec = copy.deepcopy(PROFILE)
  fields = {
    "type": "role",
    "uid": "entity",
    "node": "machine",
    "pdu": "hub",
    "ports": "taps",
    "nodeset": "batch",
    "gpu_devices": "modules",
    "power_default_limit": "wattage",
    "kind": "measurement",
    "port": "outlet",
  }
  # Vocabulary values, never compiler code, are translated.
  for key in ("equipment", "module", "connection", "source"):
    for label, v in spec[key].items():
      if isinstance(v, str):
        spec[key][label] = fields.get(v, v)

  def adapt(v):
    if isinstance(v, dict):
      return {fields.get(k, k): adapt(x) for k, x in v.items()}
    if isinstance(v, list):
      return list(map(adapt, v))
    return fields.get(v, v)

  old, _, (one, _) = process(tmp_path / "a", sample())
  new, _, (two, _) = process(tmp_path / "b", adapt(sample()), spec)
  rule = dict(windows=5, unit="mW", capacity=2000000)
  assert old == new and canonical(one, rule) == canonical(two, rule)


@pytest.mark.parametrize("word,answer", [("1.2 kW", 1200000), ("1000 W", 1000000), ("9 mW", 9), ("1000.001W", 1000001)])
def test_units(word, answer):
  assert power(word, PROFILE["module"]["units"]) == answer


@pytest.mark.parametrize(
  "bad",
  [
    None,
    True,
    123,
    "42",
    "42 Wh",
    "42 kVA",
    "6.2 MW",
    "-5 W",
    "0 W",
    "1e9 W",
    "0.000001 W",
    "1 W / h",
    "1 W + 2 W",
    "TBD",
    "2 kW per chip",
  ],
)
def test_no_inferred_units(tmp_path, bad):
  docs = sample()
  docs[0]["gpu_devices"]["G0"]["power_default_limit"] = bad
  stats, pools, (f, _) = process(tmp_path, docs)
  assert stats["matched_with_ratings"] == len(f["weights"]) == 5 and len(pools) == 1


def test_inverse_exceptions(tmp_path):
  docs = sample()
  docs[6]["ports"]["0"] = [docs[0]["uid"], "unknown_device"]
  docs[1]["pdu"][0]["port"] = 90
  stats, pools, (f, t) = process(tmp_path, docs)
  assert stats["matched_with_ratings"] == 4 and pools
  assert stats["connections"]["unmatched_incoming"] == 1 and stats["connections"]["unmatched_outgoing"] == 2
  assert stats["issues"]["unresolved_shared_outlet"] == 1
  assert t["n_resources"] == 2
  docs[-1]["ports"]["1"] = [docs[-1]["ports"]["1"][0]] * 2
  st, pools, pairs = process(tmp_path, docs)
  assert st["unreadable_outlets"] and pools and pairs is None


def test_instruments_and_aggregates(tmp_path):
  docs = sample()
  docs[0]["pdu"][1].pop("kind")
  docs[1]["gpu_devices"]["G0"]["model"] = "GP5"
  stats, pools, (f, t) = process(tmp_path, docs)
  assert not pools and stats["cohorts"] == {"mixed_population": 1}
  assert stats["issues"]["mixed_resource_roles"] == 6 and not f["weights"]
  docs = sample()
  docs[0]["pdu"].append(dict(docs[0]["pdu"][0]))
  stats, pools, _ = process(tmp_path, docs)
  assert stats["matched_with_ratings"] == 5 and len(pools) == 1
  docs = sample()
  docs[0]["gpu_devices"]["G1"] = dict(docs[0]["gpu_devices"]["G0"])
  stats, pools, _ = process(tmp_path, docs)
  assert stats["matched_with_ratings"] == 5 and not pools


def test_duplicate_claims(tmp_path):
  docs = sample()
  stats, pools, match = process(tmp_path, [*docs, docs[0]])
  assert match is not None and not stats["tainted"] and len(pools) == 1
  emit(tmp_path, [*docs, dict(docs[0], pdu=[])])
  stats, pools, match = assemble(discover(tmp_path)[0])
  assert not pools and stats["tainted"] and match is None
  (tmp_path / "10").write_text('{"uid":1,"uid":2}')
  assert assemble(discover(tmp_path)[0])[0]["tainted"]


def test_witness_and_no_self_report(tmp_path):
  f = dict(weights=[5, 5, 5, 3, 3, 3], exclusive=[[0, 1], [1, 2], [0, 2], [3], [4], [5]])
  p = dict(windows=5, unit="mW", capacity=12)
  header = bound(f, p)
  assert len(header["witness"]) == 3
  answer = solve(f, p)
  assert answer["optimal"] and answer["windows"] == 3
  cases, tests, _ = battery(header, answer["plan"])
  assert cases["forged"]["status"] == "fail"
  assert tests["isolate_resource_exclusive"]["status"] == "fail"
  assert tests["isolate_aggregate_budget"]["status"] == "fail"
  other = copy.deepcopy(header)
  other["recipe"]["observed"]["weights"][0] = 1
  assert evaluate(other, b'{"plan":[]}')["status"] == "indeterminate"
  with pytest.raises(Outside):
    bind(f, p, header["source"], [0, 3])
  with pytest.raises(Outside):
    bind(f, p, header["source"], [0, 0])
  assert evaluate(header, b'{"plan":[],"plan":[]}')["status"] == "error"
  assert current(header)["study"] == p
  file = tmp_path / "plan"
  file.write_text(json.dumps({"plan": answer["plan"]}))
  alias = tmp_path / "alias"
  alias.symlink_to(file)
  assert from_file(header, alias)["status"] == "indeterminate"
  assert from_file(header, file)["status"] == "pass"


def test_exhaustive():
  rng = Random(6713)
  for size in range(2, 7):
    for _ in range(5):
      f = dict(
        weights=[rng.randrange(1, 9) for i in range(size)],
        exclusive=[sorted(rng.sample(range(4), rng.randint(1, 2))) for i in range(size)],
      )
      o = dict(windows=rng.randint(2, 4), unit="mW", capacity=rng.randrange(5, 15))
      options = [
        v for a in product(range(o["windows"]), repeat=size) if (v := oracle(f, o, dict(plan=list(a)))[1]) is not None
      ]
      sol = solve(f, o)
      if options:
        assert sol["status"] == "pass" and sol["optimal"] and sol["windows"] == min(x[0] for x in options)
        assert oracle(f, o, dict(plan=sol["plan"]))[0] == "pass"
      else:
        assert sol["status"] == "infeasible"


def test_binding_and_rollback(tmp_path):
  raw = tmp_path / "raw"
  old = tmp_path / "old"
  updated = tmp_path / "changed"
  emit(raw / "A", sample())
  emit(raw / "B", sample(["600 W"] * 6, "other"))
  stamp = dossier.build(raw, old, many=True)
  assert stamp["classes"] < stamp["variants"] and stamp["eligible"] == 2
  observed = json.loads((old / "release/catalog.json").read_bytes())
  key = next(k for k, v in observed["tasks"].items() if v["family"] == "batch")
  task = old / "release/harbor/primary/tasks" / observed["tasks"][key]["representative"]
  submission = task / "solution/design.json"
  assert dossier.score(raw, old, stamp["content"], key, submission)["reward"] == 1
  (raw / "A" / "0").rename(raw / "A" / "moved.py")
  assert dossier.verify(raw, old, stamp["content"])["content"] == stamp["content"]
  (raw / "A" / "moved.py").write_text('{"type":"node"}')
  with pytest.raises(ValueError):
    dossier.score(raw, old, stamp["content"], key, submission)
  second = dossier.build(raw, updated, many=True, previous=(old, stamp["content"]))
  assert second["eligible"] == 1 and second["content"] != stamp["content"]
  assert dossier.verify(raw, updated, second["content"])["content"] == second["content"]
  submission.write_text("{}")
  with pytest.raises(ValueError):
    dossier.build(raw, tmp_path / "bad", many=True, previous=(old, stamp["content"]))
  with pytest.raises(ValueError):
    dossier.build(raw, tmp_path / "wrong", pin="invalid")
  assert not (tmp_path / "bad").exists()
