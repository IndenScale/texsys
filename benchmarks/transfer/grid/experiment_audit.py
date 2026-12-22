"""Independent attempt-level audit of both interfaces for the two non-blind resource collections."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from census import HERE, ROOT, evaluate, oracle, file_sha, load, write, require, fingerprint
from audit import controls
from adjudicate import check_case
from observations import reconcile
from texsys.environments.verify import evaluate as initial
from harbor_pack import inventory


def inspect(folder, entry, profile):
  r = profile["recipe"]
  batch = r["family"] == "batch"
  turns = []
  for i, action in enumerate(entry["turns"], 1):
    loc = folder / str(i)
    if action["status"] == "protocol":
      require(not (loc / "design.json").exists(), "Unrecorded submission")
      turns.append(dict(status="protocol", length=action["finish"] == "length"))
      continue
    raw = (loc / "design.json").read_bytes()
    candidate = load(loc / "design.json")
    result = (evaluate if batch else initial)(profile, raw)
    saved = load(loc / "checks.json")
    require(
      all(saved.get(k) == v for k, v in result.items())
      and action["status"] == result["status"]
      and action["candidate"] == result["candidate"] == fingerprint(candidate),
      "Candidate or observations drift",
    )
    if batch:
      status, vec = oracle(r["observed"], r["study"], candidate)
      require(status == result["status"], "Independent status mismatch")
      if vec:
        require((result["quality"]["value"], result["metrics"]["peak"]) == vec, "Independent objective mismatch")
    else:
      ok = check_case(r, loc, action)
      require(ok["classification"] not in ("false_accept", "false_reject"), "Independent decision mismatch")
      if result["issue"] is None:
        reconcile(r, candidate, result)
    turns.append(
      dict(
        status=result["status"],
        candidate=result["candidate"],
        digest=result["digest"],
        issue=result["issue"],
        rules=action["rules"],
        quality=result["quality"],
      )
    )
  return dict(kind=r["family"], turns=turns, reward=entry["reward"], seconds=entry["seconds"])


def audit(datasets, traces, anchor):
  require(fingerprint(inventory(datasets)) == anchor["fingerprint"], "Packaged dataset drift")
  result = {}
  for data in sorted(datasets.iterdir()):
    pins = {}
    records = {}
    for role in ("direct", "code"):
      root = traces / (data.name + "-" + role)
      _, log, _ = controls(data, root)
      pins[role] = file_sha(root / "run.json")
      require(
        log["runner"]
        == file_sha(
          ROOT / ("benchmarks/engineering/evaluate_model.py" if role == "direct" else "benchmarks/transfer/program.py")
        )
        and (log["model"], log["max_turns"], log["max_tokens"], log["temperature"])
        == ("Qwen4-35B-A3B-oQ8e", 3, 3072, 0),
        "Incorrect model run",
      )
      if role == "code":
        gate = load(root / "independent.json")
        require(
          gate["adapter"] == file_sha(HERE / "experimental.py")
          and gate["run"] == pins[role]
          and log["control"] == pins["direct"],
          "Incorrect instrumentation",
        )
      for r in log["results"]:
        name = r["task"]
        item = data / "tasks" / name
        profile = load(item / "tests/contract.json")
        records.setdefault(name, {})[role] = inspect(root / name, r, profile)
    tallies = {
      role: dict(Counter(t["status"] for row in records.values() for t in row[role]["turns"]))
      for role in ("direct", "code")
    }
    result[data.name] = dict(runs=pins, records=records, attempts=tallies, classes=len(records))
    print(data.name, len(records), tallies)
  return result


def main(base, out):
  before = load(base / "dataset.json")["archives"]["dev"]
  after = load(base / "expanded/measure.json")["delta"]
  rows = dict(
    dev=audit(base / "dev-01/release/harbor", base / "dev-model", before),
    added=audit(base / "expanded/harbor", base / "extra-model", after),
  )
  write(out, dict(runner=file_sha(Path(__file__)), adapter=file_sha(HERE / "experimental.py"), study=rows))
  print(file_sha(out))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("base", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  main(a.base.resolve(), a.out.resolve())
