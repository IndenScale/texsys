"""Re-check both prior closures and run both frozen compilers on the newly registered source groups."""

from __future__ import annotations
from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from collections import Counter
import multiprocessing
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from site_sources import check, read, sign, file_sha, receipt, STAGES, LINKS  # noqa:E402
import read_scopes as duty  # noqa:E402

sys.path.insert(0, str(HERE.parent / "provenance"))
import baseline as ledger  # noqa:E402
from register_links import digest, encode  # noqa:E402

ROSTER = "sha256:b4b451019c48874eaf9ae037acb024380c639b738f3ff8588b1d38d93252a207"
PREVIOUS = duty.BEFORE
READER = "sha256:19a6d07b5b32f1763599e9f4ce26100110988f0e50449c88d270e4dbfb613a57"
PROTOCOL = "sha256:6dac19e77995df92de789b18f4d30fb306906658dea620088e89fbba665e1741"


def source(w, phase, k):
  return w / "originals" / phase / k / "f000.pdf"


def collect(w, pin):
  old = w.parent / "survey33"
  data = w.parent / "links32"
  origins = receipt(w, ROSTER)["subjects"]
  f = w / "delivery.json"
  check(pin and file_sha(f) == pin, "Unregistered corpus")
  sites = read(f)
  check(sites["index"] == ROSTER and sites["entries"].keys() == origins.keys(), "Missing transfer")
  check(
    file_sha(old / "resilient/method.json") == PROTOCOL and file_sha(old / "before.json") == PREVIOUS,
    "Changed original baseline",
  )
  rows = {k: {} for k in STAGES}
  registry = duty.incumbent.files(old)
  before = read(old / "before.json")
  prior = {}
  signatures = {}
  for phase in STAGES:
    group = old / "before" / (phase + ".json")
    file = old / "duties" / (phase + ".json")
    storage = old / "resilient" / (phase + ".json")
    check(
      before["phases"][phase] == file_sha(group)
      and file_sha(storage)
      == {
        "dev": "sha256:9a97fee7e6a50470d7b8dfc24cbe1478cb688b2cdeca44ade9f4701466489a90",
        "first": "sha256:06ed5f2e92b7293946f7d5d37a32bcf84d0465f02e92abb3f783e0c6770556d8",
        "second": "sha256:eb4d179563666f77953d76e47702864d1d4c202becd5e5016b65396a0e6ebf5d",
      }[phase]
      and file_sha(file) == read(storage)["observed"],
      "Different historical results",
    )
    prior.update(read(group)["records"])
    signatures.update(read(file)["records"])

  def put(batch, k, kind, label, state, sha, path, known=None, exposure=None):
    check(batch in STAGES and not any(k in r for r in rows.values()), "Repeated ID")
    if sha:
      check(not path.is_symlink() and file_sha(path) == sha, "Source mismatch")
      target = source(w, batch, k)
      target.parent.mkdir(exist_ok=True, parents=True)
      if not target.exists():
        with target.open("xb") as s:
          s.write(path.read_bytes())
      check(not target.is_symlink() and file_sha(target) == sha, "Projection changed")
    rows[batch][k] = dict(group=kind, identity=label, receipt=state, source=sha, incumbent=known, duty=exposure)

  for k, r in registry.items():
    put(
      "dev",
      k,
      "reference",
      r["publication"],
      r["status"],
      r["digest"],
      old / "originals" / r["phase"] / k / "f000.pdf",
      prior[k],
      signatures[k],
    )
  for k, item in sites["entries"].items():
    r = origins[k]
    path = w / "media" / (k + ".pdf")
    check(
      item["origin"] == ROSTER
      and item["key"] == k
      and dict(read(path.with_suffix(".json")), canonical=item["canonical"]) == item,
      "Different raw site link",
    )
    put(r["phase"], k, "site", r["series"], item["status"], item["source"], path)
  members = {}
  for phase in STAGES:
    pool, incumbent = ledger.confirmed(data, LINKS, phase)
    members[phase] = {k: r for k, r in pool["members"].items() if r["phase"] == phase}
    for k, r in pool["entries"].items():
      if r["phase"] != phase or r["kind"] != "documents":
        continue
      check(not r["files"] or set(r["files"]) == {"f00000.pdf"}, "Different device carrier")
      path = data / "originals" / str(r["batch"]) / k / "f00000.pdf"
      sha = r["files"].get("f00000.pdf", {}).get("sha")
      check(not sha or sha == r["source"], "Different extracted document")
      put(phase, k, "equipment", r["component"], r["download"], sha, path, incumbent["records"][k])
  seen = {}
  for phase, items in rows.items():
    for k, r in sorted(items.items(), key=lambda t: (t[1]["group"] != "reference", t[0])):
      r["canonical"] = seen.setdefault(r["source"], k) if r["source"] else None
    check(all(set(x["documents"]) <= items.keys() for x in members[phase].values()), "Missing attached file")
    check(
      {f for f in (w / "originals" / phase).rglob("*") if f.is_file()}
      == {source(w, phase, k) for k, r in items.items() if r["source"]},
      "Wrong source set",
    )
  return rows, members


def main(w, pin):
  check(
    digest(encode(duty.locked())) == READER and ledger.policy()["engine"] == duty.incumbent.ENGINE,
    "Official software changed",
  )
  batches, members = collect(w, pin)
  proofs = {}
  for phase, r in batches.items():
    start = monotonic()
    batch = w / "before" / (phase + ".json")
    if batch.exists():
      raise ValueError("Use a new baseline for an independent replay")
    # Repeat identical media for both readers before deduplication and compare with historic per-source outputs.
    valid = [k for k, u in r.items() if u["source"]]
    _, results, job = ledger.old.shard(w, ledger.ENGINE, phase, valid)
    cases = [(k, source(w, phase, k), dict(status=x["receipt"], digest=x["source"])) for k, x in r.items()]
    timing = {}
    with ProcessPoolExecutor(max_workers=6, mp_context=multiprocessing.get_context("spawn")) as pool:
      for k, reading, ms in pool.map(duty.one, cases):
        prev = results.get(k)
        x = r[k]
        x["repeat"] = dict(
          mixed=None
          if x["incumbent"] is None or not prev
          else {f: x["incumbent"][f] for f in ("admission", "observed", "solved", "verified", "issues")}
          == {f: prev[f] for f in ("admission", "observed", "solved", "verified", "issues")},
          cooling=None if x["duty"] is None else x["duty"] == reading,
        )
        x["duty"] = reading
        x["incumbent"] = prev or ledger.missing(dict(status="unavailable", download=x["receipt"]))
        timing[k] = ms
    card = dict(
      format="texsys.publications.prior/1",
      phase=phase,
      delivery=pin,
      engine=ledger.ENGINE,
      reader=READER,
      records=r,
      devices=members[phase],
      timing=timing,
      job=job,
      wall_seconds=round(monotonic() - start, 6),
    )
    proofs[phase] = sign(batch, card)
    print(phase, len(r), len(valid), job["status"], round(card["wall_seconds"], 3), flush=True)
  result = dict(
    format="texsys.publications.lock/1",
    roster=ROSTER,
    delivery=pin,
    history=PREVIOUS,
    links=LINKS,
    program=file_sha(Path(__file__)),
    mixed=ledger.policy(),
    reader=READER,
    phases=proofs,
    cohorts=dict(Counter(v["group"] for r in batches.values() for v in r.values())),
  )
  print(result["cohorts"], sign(w / "before.json", result), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("pin")
  a = p.parse_args()
  main(a.home.resolve(), a.pin)
