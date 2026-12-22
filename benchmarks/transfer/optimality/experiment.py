"""Run the same previous solver and both unchanged model policies on the sealed unseen tasks."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "mixed"))
import review  # noqa:E402
from review import jobs, model, qual, active, program, file_digest, load, put, require, fingerprint, inventory  # noqa:E402

SEAL = "sha256:733f8701830f5db4648d728f0f694377187c345dbd19ce55ec9f5475fe63cbc6"
PANEL = "sha256:09628fa0c6f6644cba93657e2370eed5a166b08dc4be696899b12cc62a03094a"
RELEASE = "sha256:9578b009566786de10257209f5454ddf7a97e7bf4fcfd050e71f1ec6a96c9efd"
BEFORE = "sha256:27d4f8921e8e01fb6f7f208f47fd1217847b379a97f9c980289c245e0e46f01e"
IMAGE = qual.fixed.IMAGE
transfer = qual.fixed.settings


def scope(home):
  plan = home / "unseen-first-study.json"
  receipt = home / "unseen-first/receipt.json"
  require(
    file_digest(plan) == PANEL
    and file_digest(receipt) == RELEASE
    and file_digest(home / "registration.json") == SEAL
    and file_digest(home / "before/receipt.json") == BEFORE,
    "Unpinned study",
  )
  report = load(plan)
  registration = load(home / "registration.json")
  require(
    all(file_digest(HERE.parents[2] / name) == v for name, v in registration["programs"].items()),
    "Registered study changed",
  )
  require(
    report["original"] == BEFORE
    and report["overlay"] == RELEASE
    and report["registration"] == SEAL
    and load(receipt)["source"] == BEFORE,
    "Source changed",
  )
  old = home / "before/run/work"
  earlier = load(home / "before/run/report.json")
  require(earlier["tasks"].keys() == report["tasks"].keys(), "Subject loss")
  cohorts = {}
  codes = set()
  for key, v in report["tasks"].items():
    require(all(v[k] == x for k, x in earlier["tasks"][key].items()), "Task drift")
    if v["task"] != v["representative"] or not v["target"]:
      continue
    item = old / v["package"]
    tier = item.parent.parent
    root = tier.relative_to(old).as_posix()
    code = item.name
    require(
      code not in codes
      and file_digest(item / "environment/public/record.json") == v["public"]
      and load(item / "tests/contract.json")["digest"] == v["contract"],
      "Changed observation",
    )
    codes.add(code)
    _, _, view = model.runner.binding(item)
    batch = cohorts.setdefault(
      root.replace("/", "-"), dict(root=root, dataset=file_digest(tier / "dataset.toml"), tasks={})
    )
    require(batch["root"] == root and not v["quality_certificate"], "Mixed policy")
    batch["tasks"][code] = dict(
      task_key=key,
      contract=v["contract"],
      family=v["family"],
      novel=v["fresh"],
      form=v["form"],
      bundled=v["bundled"],
      **view,
    )
  for batch in cohorts.values():
    tier = old / batch["root"]
    require(
      set(batch["tasks"]) == {p.name for p in (tier / "tasks").iterdir()}
      and len({t["observation"] for t in batch["tasks"].values()}) == len(batch["tasks"]),
      "Unknown or repeated observation",
    )
    batch["tree"] = fingerprint(inventory(tier))
  require(
    len(codes) == report["proofs"]["primary"] and active.fingerprint(transfer(home)[0]) == qual.POLICY, "Baseline drift"
  )
  return dict(
    format="texsys.optimality.campaign/1",
    registration=SEAL,
    study=PANEL,
    release=RELEASE,
    hard=BEFORE,
    protocol=registration["model"],
    versions=model.runner.code_pins(model),
    previous=qual.POLICY,
    policy=file_digest(Path(__file__)),
    methods={m.__name__: file_digest(Path(m.__file__)) for m in (jobs, review, qual)},
    image=IMAGE,
    batches=cohorts,
  )


def verified(home, pin):
  p = home / "model-panel.json"
  require(pin and file_digest(p) == pin and load(p) == scope(home), "Untagged model input")
  return load(p)


def run(home, pin):
  panel = verified(home, pin)
  target = home / "agents"
  target.mkdir(exist_ok=True)
  for name, batch in sorted(panel["batches"].items()):
    tier = home / "before/run/work" / batch["root"]
    out = target / name
    if not out.exists():
      model.runner.run(tier, out, model.MODEL, model)
    traces = review.model_trace(out, batch)
    for role, rows in traces.items():
      for key, row in rows.items():
        require(not row.get("interruption") and row["task"] == key, "Unfinished inference")
        record, word, binding = model.runner.binding(tier / "tasks" / key)
        require(all(row[k] == v == batch["tasks"][key][k] for k, v in binding.items()), "Observation changed")
        active.prompt_chain(
          model.MODEL, program.base.PROTOCOL if role == "direct" else program.POLICY, record, word, out / role, row
        )
      print(
        name, role, dict(Counter(row["reward"] for row in rows.values())), file_digest(out / "run.json"), flush=True
      )
  verified(home, pin)


def prior(home, pin):
  panel = verified(home, pin)
  target = home / "prior"
  target.mkdir()
  desc, seeds = transfer(home)
  put(target / "policy.json", desc)
  entries = {}
  for name, batch in sorted(panel["batches"].items()):
    for key, row in sorted(batch["tasks"].items()):
      task = home / "before/run/work" / batch["root"] / "tasks" / key
      record, _, view = model.runner.binding(task)
      require(view["observation"] == row["observation"], "Prior input drift")
      seed = seeds[row["family"]]
      item = dict(
        contract=row["contract"],
        observation=row["observation"],
        signature=seed["signature"],
        batch=name,
        novel=row["novel"],
        family=row["family"],
      )
      start = perf_counter()
      try:
        _, candidate = program.sandbox(seed["code"], record, IMAGE)
        if len(program.base.encode(candidate).encode()) > record["resources"]["bytes"]:
          raise ValueError("byte budget")
      except (ValueError, RecursionError, OverflowError, TypeError, UnicodeError) as exc:
        item.update(status="action_error", reason=type(exc).__name__, detail=str(exc)[:96])
      else:
        loc = target / key / "design.json"
        loc.parent.mkdir()
        program.base.write(loc, candidate)
        item.update(status="submitted", candidate=file_digest(loc))
      item["wall_ms"] = round((perf_counter() - start) * 1000, 4)
      entries[key] = item
      if len(entries) % 20 == 0:
        print(len(entries), flush=True)
  verified(home, pin)
  report = dict(
    selection=pin,
    policy=file_digest(target / "policy.json"),
    entries=entries,
    counts=dict(Counter(v["status"] for v in entries.values())),
  )
  p = target / "report.json"
  put(p, report)
  print(file_digest(p), report["counts"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("step", choices=["plan", "prior", "model"])
  p.add_argument("pin", nargs="?")
  a = p.parse_args()
  base = a.home.resolve()
  if a.step == "plan":
    q = scope(base)
    loc = base / "model-panel.json"
    if loc.exists():
      require(load(loc) == q, "Existing panel changed")
    else:
      put(loc, q)
    print(file_digest(loc), {k: len(v["tasks"]) for k, v in q["batches"].items()})
  else:
    (prior if a.step == "prior" else run)(base, a.pin)
