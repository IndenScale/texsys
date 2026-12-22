"""Reproduce the earlier engines on the exact static pages, recording non-assignment and failed acquisitions."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys
import shutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2] / "tools/environment_factory"
sys.path.insert(0, str(HERE))
import origins as source  # noqa:E402
from origins import load, pin, check, digest, emit  # noqa:E402

REGISTRY = "sha256:3d2dba68effd47ead9347db146f5f1c83e8370195873191b6d99da2adf1e3862"
TOOLS = {
  "mixed": "sha256:14f36fbeab12caf58a9daa95c7c789c551c19776556a56eb1f62a020d48604ad",
  "tables": "sha256:39b79f66a50e1d26d05755f7d2c085e157957d775d3348fba6718b8a9962be1f",
}
STAGES = ("pilot", *source.PHASES)


def roster(home):
  r = load(home / "registry.json")
  check(pin(home / "registry.json") == REGISTRY and source.enroll(home) == r, "Guide population drift")
  return r


def session(w, stage, ref):
  r = roster(w)
  subset = w / (stage + ".json")
  check(ref and pin(subset) == ref, "Changed or incomplete download receipt")
  checkpoint = load(subset)
  subjects = r["subjects"]
  if stage == "pilot":
    cohort = r["order"][:20]
    cutoff = cohort
  else:
    cohort = [k for k in r["order"] if subjects[k]["phase"] == stage]
    cutoff = r["order"][: r["order"].index(cohort[-1]) + 1]
  check(checkpoint["registry"] == REGISTRY and set(cutoff) == checkpoint["receipts"].keys(), "Mismatched checkpoint")
  result = {}
  for k in cohort:
    check(pin(w / "receipts" / (k + ".json")) == checkpoint["receipts"][k], "Modified original receipt")
    d = source.verified(w, k, subjects[k], REGISTRY)
    name = "G" + digest(subjects[k]["url"].encode())[7:31]
    check(name not in result, "Label collision")
    result[name] = d
  return result


def stage_home(w, stage, ref):
  records = session(w, stage, ref)
  path = w / "blind" / stage
  shards = {}
  keys = sorted(records)
  for j in range(0, len(keys), 20):
    label = "block" + str(j // 20)
    block = keys[j : j + 20]
    shards[label] = block
    for name in block:
      dest = path / label / name
      dest.mkdir(parents=True, exist_ok=True)
      d = records[name]
      if d["sha"] and not (dest / "paper").exists():
        shutil.copyfile(w / "raw" / d["guide"] / "document", dest / "paper")
  return emit(
    w / "blind" / (stage + ".json"),
    dict(registry=REGISTRY, phase=stage, checkpoint=ref, reader=pin(Path(__file__)), records=records, blocks=shards),
  )


def trusted(w, stage, ref):
  m = w / "blind" / (stage + ".json")
  check(pin(m) == ref, "Invalid raw population")
  b = load(m)
  check(b["registry"] == REGISTRY and b["phase"] == stage and b["reader"] == pin(Path(__file__)), "Changed identity")
  docs = session(w, stage, b["checkpoint"])
  check(
    b["records"] == docs and sorted(k for s in b["blocks"].values() for k in s) == sorted(docs), "Unaccounted records"
  )
  root = w / "blind" / stage
  check(not root.is_symlink() and {d.name for d in root.iterdir()} == b["blocks"].keys(), "Lost shard")
  for label, keys in b["blocks"].items():
    folder = root / label
    check(not folder.is_symlink() and {d.name for d in folder.iterdir()} == set(keys), "Partial collection")
    for k in keys:
      path = folder / k
      want = {"paper": docs[k]["sha"]} if docs[k]["sha"] else {}
      check(path.is_dir() and not path.is_symlink() and {p.name: pin(p) for p in path.iterdir()} == want, "Input drift")
  return b


def mixed(w, raw, out, label, records):
  sys.path.insert(0, str(ROOT / "collection"))
  import assemble as app

  token = TOOLS["mixed"]
  check(app.fingerprint(app.freeze()) == token, "Different compilation")
  build = app.build(raw, out, engine=token, workers=2)
  root, record, index = app.trusted(out, build["receipt"], app.freeze(), raw)
  observations = app.read(root / "plan.json")["groups"]
  rows = {k: dict(roles=observations[k]["roles"], **v) for k, v in index["groups"].items()}
  check(rows.keys() == records.keys() and not record["product_release"], "Incomplete report")
  return dict(groups=rows, receipt=build["receipt"], content=record["content"], summary=index["summary"])


def tables(w, raw, out, label, records):
  sys.path.insert(0, str(ROOT / "dispatch"))
  import intake_studies as app

  missing = [label + "/" + k for k, d in records.items() if not d["sha"]]
  inputs = ({label: raw}, missing, {})
  method = app.policy()
  token = TOOLS["tables"]
  check(app.fingerprint(method) == token, "Different selection")
  code = app.batch.material.regular(w.parent / "planes43/upstream.py.txt")
  tgz = w.parent / "corpus/qmk_firmware.tgz"
  receipt = app.build(inputs, out, tgz, code, token)
  _, _, links, record = app.trusted(out, receipt, method, inputs)
  rows = {k: links[label + "/" + k] for k in records}
  check(len(rows) == len(links) and not record["product_release"], "Incomplete selection")
  return dict(groups=rows, receipt=receipt, content=record["identity"], summary=record["states"])


def measure(w, stage, raw_pin, mode):
  t = monotonic()
  cohort = trusted(w, stage, raw_pin)
  root = w / "old" / stage / mode
  receipts = {}
  groups = {}
  for q, keys in cohort["blocks"].items():
    parents = {k: cohort["records"][k] for k in keys}
    raw = w / "blind" / stage / q
    out = root / q
    path = root / (q + ".json")
    if not path.exists():
      begin = monotonic()
      block = (mixed if mode == "mixed" else tables)(w, raw, out, q, parents)
      emit(path, dict(raw=raw_pin, mode=mode, method=TOOLS[mode], block=block, seconds=round(monotonic() - begin, 6)))
    m = load(path)
    check(
      m["raw"] == raw_pin
      and m["mode"] == mode
      and m["method"] == TOOLS[mode]
      and m["block"]["groups"].keys() == parents.keys()
      and m["block"]["receipt"] == pin(out / "receipt.json"),
      "Detached baseline",
    )
    receipts[q] = pin(path)
    groups.update(m["block"]["groups"])
    print(stage, mode, q, len(keys), m["seconds"], flush=True)
  check(groups.keys() == cohort["records"].keys() and trusted(w, stage, raw_pin) == cohort, "Materials changed")
  counts = Counter(r["admission"] if mode == "mixed" else r["status"] for r in groups.values())
  token = emit(
    root.parent / (mode + ".json"),
    dict(inputs=raw_pin, mode=mode, phase=stage, method=TOOLS[mode], shards=receipts, records=groups, states=counts),
  )
  print(token, dict(counts), round(monotonic() - t, 5), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=STAGES)
  p.add_argument("mode", choices=("prepare", *TOOLS))
  p.add_argument("pin")
  args = p.parse_args()
  home = args.home.resolve()
  if args.mode == "prepare":
    print(stage_home(home, args.phase, args.pin), flush=True)
  else:
    measure(home, args.phase, args.pin, args.mode)
