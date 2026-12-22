"""Reconcile three submission policies over the pinned, unregistered directory studies."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from publish import ROOT, load, require, file_digest, put  # noqa: E402
from audit import controls  # noqa: E402
from compare_interfaces import review, summary  # noqa: E402
from quality import improve, check  # noqa: E402
from reuse import assignment, digest, encode, evaluate  # noqa: E402
from adjudicate import judge  # noqa: E402
from observations import reconcile  # noqa: E402
from transfer_analysis import summarize  # noqa: E402


def registry(stage, table, sources):
  out = {}
  for key, (sig, contract, record, _) in assignment(sources).items():
    package = key.lower().replace("/", "-")
    if stage == "blind":
      meta = table["issues"][key]
      row = dict(
        novel=meta["novel"], class_id=meta["global_rep"], source=meta["medium"], representative=meta["local"] == key
      )
      require(meta["local"].lower().replace("/", "-") == meta["package"], "Wrong package")
    else:
      meta = table["links"][package]
      require(meta["contract"] == sig, "Source contract drift")
      row = dict(
        novel=meta["alias"].startswith(stage + "/"),
        class_id=meta["alias"],
        source=meta["site"],
        representative=package == meta["representative"],
      )
    out[key] = dict(**row, package=package, contract=sig, record=digest(encode(record)), kind=record["kind"])
  require(len(out) == len(table["issues" if stage == "blind" else "links"]), "Registration drift")
  return out


def certify(frozen, rows, sources, base, retries):
  algorithms = frozen["tasks"]
  proofs = {}
  changes = defaultdict(Counter)
  failures = Counter()
  keys = assignment(sources)
  for key, row in sorted(rows.items()):
    sig, contract, record, _ = keys[key]
    alg = algorithms[key]
    require(alg["solution"] == frozen["seeds"][row["kind"]]["signature"], "Reused program drift")
    require(
      alg["contract"] == sig and row["kind"] == alg["kind"] and row["record"] == alg["record"], "Reused input drift"
    )
    source = next(folder / key for folder in sources if (folder / key / "contract.json").is_file())
    upper = check(contract, load(source / "reference.json"))["quality"]
    plan, lower, method = improve(contract["recipe"], upper)
    value = upper["value"]
    if plan:
      value = min(value, check(contract, dict(plan=plan))["quality"]["value"])
    bound = max(lower, upper["lower_bound"])
    require(bound <= value, "Inconsistent bound")
    proofs[key] = dict(lower=bound, method=method, witness=value)
    changes[row["class_id"]][alg["status"]] += 1
    if alg["status"] == "action_error":
      entry = retries["results"][key]
      require(entry["contract"] == sig, "Repetition drift")
      failures[entry.get("detail", entry["status"])] += 1
      continue
    design = load(base / "reuse-78/candidates" / key / "design.json")
    verdict = evaluate(contract, encode(design))
    truth = judge(contract["recipe"], design)
    require(
      verdict["digest"] == alg["score"]
      and verdict["status"] == alg["status"]
      and verdict["candidate"] == alg["candidate"],
      "Reused outcome drift",
    )
    require(
      bool(verdict["reward"]) == (truth is not None) and truth == alg.get("objective"),
      "Independent adjudication mismatch",
    )
    if truth is not None:
      require(bound <= truth == verdict["quality"]["value"], "Inconsistent objective")
    if not verdict["issue"]:
      reconcile(contract["recipe"], design, verdict)
  groups = {
    "unmerged": list(rows),
    "representatives": [k for k, r in rows.items() if r["representative"]],
    "aliases": [k for k, r in rows.items() if not r["representative"]],
  }
  return proofs, dict(
    groups={k: summarize(keys, algorithms, proofs) for k, keys in groups.items()},
    varying={k: dict(v) for k, v in changes.items() if len(v) > 1},
    repeated_errors=dict(failures),
  )


def main(base, stage):
  grid = stage == "reserve"
  work = base / ("physical8" if grid else "intake7")
  release = work / ("first" if grid else "trial-1") / "release"
  pin = load(work / "model-pin.json")
  for rel, version in pin["scripts"].items():
    require(file_digest(ROOT / rel) == version, "Unpinned model runner: " + rel)
  require(file_digest(work / "measure.json") == pin["measure"], "Study changed")
  table = load(work / "measure.json")["stages"][stage]
  require(pin["content"] == table["content"] == load(release.parent / "receipt.json")["content"], "Wrong snapshot")
  sources = sorted((release / "parts").glob("*/groups")) if grid else [release / "compiled"]
  index = registry(stage, table, sources)
  frozen = load(base / "reuse-78/report.json")
  old = load(HERE / "evidence/transfer-5/program-transfer-seal.json")
  require(
    frozen["seeds"] == old["seeds"] and frozen["runner"] == old["runner"] == file_digest(HERE / "reuse.py"),
    "Frozen strategy mismatch",
  )
  retries = load(base / "retry-78.json")
  require(retries["original"] == file_digest(base / "reuse-78/report.json"), "Wrong retry set")
  proofs, transfer = certify(frozen, index, sources, base, retries)
  runs = {}
  rows = {}
  for track in ("primary", "diagnostics"):
    dataset = release / "harbor" / track
    runs[track] = {}
    direct = None
    for role, suffix in [("direct", "direct"), ("program", "code")]:
      src = work / "agent" / (track + "-" + suffix)
      _, trial, _ = controls(dataset, src)
      runner = "benchmarks/engineering/evaluate_model.py" if role == "direct" else "benchmarks/transfer/program.py"
      require(trial["runner"] == pin["scripts"][runner] and trial["manifest"] == pin["tracks"][track], "Input drift")
      require(
        (trial["model"], trial["max_tokens"], trial["temperature"], trial["max_turns"])
        == ("Qwen4-35B-A3B-oQ8e", 3072, 0, 3),
        "Unfrozen model",
      )
      if direct is None:
        direct = trial
      else:
        require(
          trial["control"] == runs[track]["direct"]
          and trial["image"] == frozen["image"]
          and trial["instrument"] == pin["scripts"]["benchmarks/transfer/compute/Containerfile"],
          "Unpaired trial",
        )
      runs[track][role] = file_digest(src / "run.json")
      for result in trial["results"]:
        task = dataset / "tasks" / result["task"]
        contract = load(task / "tests/contract.json")
        public = load(task / "environment/public/record.json")
        key = public["code"] + "/" + contract["variant"]
        reg = index[key]
        require(
          reg["representative"]
          and reg["package"] == result["task"]
          and reg["contract"] == contract["digest"]
          and reg["kind"] == result["kind"]
          and reg["record"] == digest(encode(public)),
          "Class manifest disagreement",
        )
        alg = frozen["tasks"][key]
        lower = proofs[key]["lower"]
        row = rows.setdefault(
          key,
          dict(
            **reg,
            track=track,
            lower=lower,
            reuse=dict(
              reward=int(alg["status"] == "pass"),
              outcome=alg["status"],
              objective=alg.get("objective"),
              optimal=alg.get("objective") == lower,
            ),
          ),
        )
        require(role not in row and row["track"] == track, "Double counting")
        row[role] = review(dataset, src, result, contract, proofs[key])
        if role == "program":
          require(
            result["prior"] == row["direct"]["reward"] and len(result["turns"]) == len(result["actions"]),
            "Incorrect pairing",
          )
          for turn, action in zip(result["turns"], result["actions"], strict=True):
            require(turn["index"] == action["index"] and action["raw"] == turn["response"], "Action drift")
            if turn["status"] != "protocol":
              folder = src / result["task"] / str(turn["index"])
              require(
                turn["candidate"] == action["design"]
                and digest(load(folder / "program.json")["code"].encode()) == action["source"],
                "Executable replay drift",
              )
  require(set(rows) == {k for k, v in index.items() if v["representative"]}, "Missing task")
  groups = defaultdict(list)
  for row in rows.values():
    novelty = "new" if row["novel"] else "known"
    for key in (
      "all",
      row["track"],
      novelty,
      novelty + "-" + row["track"],
      row["kind"],
      novelty + "-" + row["kind"],
      "source-" + row["source"],
    ):
      groups[key].append(row)
  metrics = {k: summary(v) for k, v in groups.items()}
  for key in ("primary", "diagnostics", "new-primary", "new-diagnostics"):
    if key in metrics:
      val = metrics[key]
      print(
        stage,
        key,
        val["tasks"],
        val["paired"],
        [(k, val[k]["passed"], val[k]["optimal"]) for k in ("direct", "program", "reuse")],
      )
  return dict(
    format="texsys.intake.interfaces/1",
    stage=stage,
    tool=file_digest(Path(__file__)),
    pin=file_digest(work / "model-pin.json"),
    reuse=file_digest(base / "reuse-78/report.json"),
    retries=file_digest(base / "retry-78.json"),
    runs=runs,
    exclusions=0,
    metrics=metrics,
    transfer=transfer,
    bounds=proofs,
    results=rows,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("phase", choices=["blind", "reserve"])
  p.add_argument("output", type=Path)
  a = p.parse_args()
  put(a.output, main(a.root, a.phase))
