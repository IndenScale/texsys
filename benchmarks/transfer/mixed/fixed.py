"""Replay pinned prior model programs once on the same anonymized observation as the fresh model."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jobs import sources, model, TRIAL, require, load, file_digest, put  # noqa:E402
import reuse  # noqa:E402

OLDER = "sha256:831790ee87bf03cd38bde3452120333ea9adcd6b29bb641fa582952454b312da"
IMAGE = "b9705b084f9c1e5e3c63114ac4f1cd235ea5ec549979a14bb8b0b47fea960d3c"
program = model.runner.program


def settings(home):
  roots = [home.parent / s for s in ("tf-program-4", "tf-program-4d", "public9/agent/dev-code")]
  previous = HERE.parent / "evidence/transfer-5/program-transfer-seal.json"
  pinned = load(previous)
  require(
    program.runtime() == IMAGE == pinned["image"] and file_digest(roots[-1] / "run.json") == OLDER, "Unverified seed"
  )
  seeds = reuse.seeds(roots, IMAGE)
  ledgers = {key: {k: v for k, v in d.items() if k != "code"} for key, d in seeds.items()}
  require(
    all(ledgers[k] == v for k, v in pinned["seeds"].items()) and ledgers["recovery"]["run"] == OLDER,
    "Seed policy changed",
  )
  return dict(
    format="texsys.portfolio.reuse/1",
    model=TRIAL,
    seeds=ledgers,
    image=IMAGE,
    script=file_digest(Path(__file__)),
    policy=file_digest(HERE / "transfer.md"),
    first=file_digest(previous),
    runner=file_digest(Path(reuse.__file__)),
  ), seeds


def run(home, dest, pin):
  frozen, algorithms = settings(home)
  require(pin == model.runner.active.fingerprint(frozen), "Wrong policy")
  dest.mkdir()
  put(dest / "policy.json", frozen)
  records = {}
  for batch, b in sorted(sources(home).items()):
    for name, row in sorted(b["tasks"].items()):
      algorithm = algorithms[row["family"]]
      root = home / "first/run/work" / b["root"] / "tasks" / name
      record, _, binding = model.runner.binding(root)
      require(binding["observation"] == row["observation"] and name not in records, "Unbound engineering observation")
      item = dict(
        contract=row["contract"],
        observation=binding["observation"],
        signature=algorithm["signature"],
        batch=batch,
        novel=row["novel"],
        family=row["family"],
      )
      start = perf_counter()
      try:
        _, candidate = program.sandbox(algorithm["code"], record, IMAGE)
        if len(program.base.encode(candidate).encode()) > record["resources"]["bytes"]:
          raise ValueError("byte budget")
      except (ValueError, RecursionError, OverflowError, TypeError, UnicodeError) as exc:
        item.update(status="action_error", reason=type(exc).__name__, detail=str(exc)[:96])
      else:
        output = dest / name / "design.json"
        output.parent.mkdir()
        program.base.write(output, candidate)
        item.update(status="submitted", candidate=file_digest(output))
      item["wall_ms"] = round((perf_counter() - start) * 1000, 4)
      records[name] = item
      if len(records) % 10 == 0:
        print(len(records), flush=True)
  require(settings(home)[0] == frozen, "Programs changed")
  dest = dest / "report.json"
  snap = dict(
    policy=file_digest(dest.parent / "policy.json"),
    selection=TRIAL,
    entries=records,
    counts=dict(Counter(v["status"] for v in records.values())),
  )
  put(dest, snap)
  print(file_digest(dest), snap["counts"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("dest", type=Path)
  p.add_argument("--expected")
  a = p.parse_args()
  if a.expected:
    run(a.home.resolve(), a.dest.resolve(), a.expected)
  else:
    print(model.runner.active.fingerprint(settings(a.home.resolve())[0]))
