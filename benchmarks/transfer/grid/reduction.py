"""Test whether the new parallel-window judge contains the original logical keyboard schedule as a special case."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import random
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/assemblies"))
import dossier  # noqa: E402
import window  # noqa: E402
from controls_window import oracle  # noqa: E402
from intake import encode, write, file_sha  # noqa: E402
from texsys.environments.verify import evaluate  # noqa: E402
from texsys.strict_json import load, loads  # noqa: E402
from publish import require  # noqa: E402


def stream(packets, intake):
  old = load(LAB / "evidence/delivery/products.json")
  require(file_sha(packets / "catalog.json") == old["summary"], "Different historical reference")
  for k, v in sorted(load(packets / "catalog.json")["tasks"].items()):
    if k.split("/")[-1] != "fixture":
      continue
    path = packets / "tasks" / (k + ".zip")
    require(file_sha(path) == v["archive"], "Old task changed")
    with ZipFile(path) as z:
      yield "archive", k, loads(z.read("contract.json").decode()), loads(z.read("design.json").decode()), False
  proof = load(LAB / "evidence/transfer-7/measure.json")
  for s, root in [("dev", intake / "dev-03"), ("blind", intake / "trial-1")]:
    results = proof["stages"][s]
    base = dossier.pipeline.read_receipt(root, results["content"])
    for k, v in sorted(results["issues"].items()):
      if v["family"] != "fixture":
        continue
      path = base / "compiled" / k
      yield s, k, load(path / "contract.json"), load(path / "reference.json"), k == v["local"]


def projected(profile):
  r = profile["recipe"]
  facts = r["observed"]
  sites = facts["sites"]
  f = dict(weights=[1] * len(sites), exclusive=[[i, facts["rows"] + j] for i, j in sites])
  p = dict(unit="operation", capacity=len(sites), windows=r["study"]["frame_limit"])
  source = dict(
    origin="urn:" + profile["digest"],
    seal=profile["digest"],
    facts=window.fingerprint(f),
    extractor=file_sha(HERE / "reduction.py"),
    evidence=profile["source"]["facts"],
  )
  return window.bind(f, p, source)


def check(profile, other, raw):
  v = evaluate(profile, raw)
  w = window.evaluate(other, raw)
  require((v["status"], v["reward"]) == (w["status"], w["reward"]), "Decision drift")
  r = other["recipe"]
  if raw:
    status, cost = oracle(r["observed"], r["study"], loads(raw.decode()))
    require(status == v["status"], "Separate computation disagrees")
    if status == "pass":
      require(v["quality"]["value"] == w["quality"]["value"] == cost[0], "Quality drift")
    else:
      require(not v["quality"] and not w["quality"], "Unqualified score")
  return w["status"]


def controls(reference, other):
  plan = reference["plan"]
  study = other["recipe"]["study"]
  n = len(plan)
  for doc in [
    reference,
    dict(plan=[study["windows"] - 1 - k for k in plan]),
    {},
    [],
    dict(plan=plan[:-1]),
    dict(plan=[0] * n),
    dict(plan=list(reversed(plan))),
    dict(plan=[True, *plan[1:]]),
    dict(plan=[study["windows"], *plan[1:]]),
    dict(reference, status="pass"),
  ]:
    yield encode(doc)
  yield b""
  rng = random.Random(7881)
  for i in range(9):
    copy = plan[:]
    a, b = rng.sample(range(n), 2)
    if i % 2:
      copy[a] = copy[b]
    else:
      copy[a], copy[b] = copy[b], copy[a]
    yield encode(dict(plan=copy))


def audit(packets, intake, out, interface):
  counts = defaultdict(Counter)
  keys = {}
  checks = {}
  for stage, name, p, design, rep in stream(packets, intake):
    contract = projected(p)
    outcomes = Counter(check(p, contract, b) for b in controls(design, contract))
    require(outcomes["pass"] >= 2 and outcomes["fail"] >= 4, "Controls failed")
    counts[stage].update(outcomes)
    counts[stage]["contracts"] += 1
    checks[stage + "/" + name] = dict(reference=p["digest"], projected=contract["digest"], outcomes=dict(outcomes))
    if stage == "blind" and rep:
      keys[name.lower().replace("/", "-")] = (p, contract)
  evidence = {}
  for method in interface:
    run = intake / "agent" / ("primary-" + method)
    manifest = load(run / "run.json")
    trials = {k["task"]: k for k in manifest["results"] if k["kind"] == "fixture"}
    require(keys.keys() == trials.keys(), "Missing task")
    for case, (p, q) in keys.items():
      for i, turn in enumerate(trials[case]["turns"], 1):
        if turn["status"] == "protocol":
          counts[method]["protocol"] += 1
          continue
        design = run / case / str(i) / "design.json"
        status = check(p, q, design.read_bytes())
        require(
          status == turn["status"] and window.fingerprint(load(design)) == turn["candidate"], "Model action drift"
        )
        counts[method][status] += 1
    evidence[method] = file_sha(run / "run.json")
  result = dict(
    format="texsys.window.reduction/1",
    engine=window.fingerprint(dossier.freeze()),
    method=file_sha(HERE / "reduction.py"),
    counts=counts,
    models=evidence,
    receipts=checks,
  )
  write(out, result)
  print(dict(counts), file_sha(out))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  for n in ["packets", "intake", "out"]:
    p.add_argument(n, type=Path)
  p.add_argument("--interface", nargs="+", choices=["direct", "code"], default=["direct"])
  a = p.parse_args()
  audit(a.packets.resolve(), a.intake.resolve(), a.out.resolve(), a.interface)
