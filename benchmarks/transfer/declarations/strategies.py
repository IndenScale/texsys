"""Retain blind and program outcomes. Evaluate the registered input-insensitive controls and independent objectives."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from hashlib import sha256

from measurement import HERE, ROOT, file_sha, fingerprint, load, write, require, encode, evaluate, calculate
from audit import controls
from harbor_pack import inventory
from comparison import frontier
from criteria import ratings


def baseline(r):
  f, o = r["observed"], r["study"]
  if r["family"] == "recovery":
    return dict(plan=[[o["max_per_type"]] * len(f["equipment"])])
  units = ratings(f)
  racks = f["racks"]
  result = [[0] * 2 * len(racks) for _ in units]
  for b in range(2):
    for j, group in enumerate(racks):
      same = list(range(b, len(units), 2))
      for i in range(group["count"]):
        result[same[i % len(same)]][b * len(racks) + j] += 1
  return dict(plan=result)


def row(profile, design, lo, raw=None):
  reference = calculate(profile["recipe"], design)
  verdict = evaluate(profile, raw if raw is not None else encode(design))
  require(verdict["reward"] == int(reference is not None), "False acceptance or rejection")
  if reference is not None:
    require(verdict["quality"]["value"] == reference and lo <= reference, "Objective drift")
  else:
    require(verdict["quality"] is None, "Value on rejected action")
  return dict(
    status=verdict["status"],
    reward=verdict["reward"],
    candidate=verdict["candidate"],
    digest=verdict["digest"],
    value=reference,
    ratio=round(lo / reference, 8) if reference else None,
    at_bound=reference == lo,
    rules=sorted({e["rule"] for e in verdict["checks"] if e["status"] != "pass"}),
    issue=verdict["issue"],
  )


def trace(path, item, profile, lo):
  turns = []
  for i, t in enumerate(item["turns"], 1):
    folder = path / item["task"] / str(i)
    require(t["index"] == i, "Step identity")
    if t["status"] == "protocol":
      require(not (folder / "design.json").exists(), "Missing design")
      turns.append(dict(status="protocol", issue=t["error"][:100]))
      continue
    raw = (folder / "design.json").read_bytes()
    result = row(profile, load(folder / "design.json"), lo, raw)
    require(
      result["digest"] == load(folder / "checks.json")["digest"]
      and t["candidate"] == result["candidate"]
      and result["status"] == t["status"],
      "Public replay drift",
    )
    if "actions" in item:
      command = item["actions"][i - 1]
      require(
        command["design"] == t["candidate"]
        and command["raw"] == t["response"]
        and command["source"] == "sha256:" + sha256(load(folder / "program.json")["code"].encode()).hexdigest(),
        "Adapter drift",
      )
    turns.append(result)
  last = (
    turns[item["submission"] - 1]
    if "submission" in item
    else dict(status="no_action", reward=0, at_bound=False, ratio=None, value=None)
  )
  require(item["reward"] == last["reward"], "Submission drift")
  return dict(
    **last,
    turns=turns,
    seconds=item["seconds"],
    prompt=sum(t["usage"]["prompt_tokens"] for t in item["turns"]),
    output=sum(t["usage"]["completion_tokens"] for t in item["turns"]),
    cut=sum(t["finish"] == "length" for t in item["turns"]),
  )


def stats(rows):
  subset = list(rows)
  groups = {}
  for k in ("constant", "direct", "program", "expert"):
    a = [r[k] for r in subset]
    ratios = [v["ratio"] for v in a if v["ratio"] is not None]
    chosen = [v for v in a if v["reward"]]
    groups[k] = dict(
      counts=dict(Counter(v["status"] for v in a)),
      attempts=dict(Counter(t["status"] for v in a for t in v.get("turns", []))),
      passed=len(chosen),
      at_bound=sum(v["at_bound"] for v in a),
      median_ratio=median(ratios) if ratios else None,
      within_10=sum(t * 11 >= 10 for t in ratios),
      **{key: round(sum(v.get(key, 0) for v in a), 3) for key in ["seconds", "prompt", "output", "cut"]},
    )
  return dict(
    classes=len(subset),
    policies=groups,
    paired=dict(Counter(f"{r['direct']['reward']}→{r['program']['reward']}" for r in subset)),
  )


def audit(w, tag, section, pin, source):
  data = w / tag / "release/harbor/primary"
  require(
    fingerprint(inventory(data.parent)) == pin["fingerprint"] and file_sha(data / "dataset.toml") == pin["manifest"],
    "Frozen dataset drift",
  )
  base = w / "agent"
  direct = base / (tag + "-direct")
  written = base / (tag + "-code")
  _, one, _ = controls(data, direct)
  _, two, _ = controls(data, written)
  compare = load(written / "independent.json")
  require(
    file_sha(direct / "run.json") == two["control"]
    and compare["run"] == file_sha(written / "run.json")
    and compare["adapter"] == file_sha(HERE / "instrument.py"),
    "Mismatched trial pair",
  )
  for test, runner in [(one, "benchmarks/engineering/evaluate_model.py"), (two, "benchmarks/transfer/program.py")]:
    require(
      test["runner"] == file_sha(ROOT / runner)
      and test["model"] == "Qwen4-35B-A3B-oQ8e"
      and (test["max_turns"], test["max_tokens"], test["temperature"]) == (3, 3072, 0),
      "Model configuration drift",
    )
  index = {
    u["name"]: (key, u)
    for key, m in source["records"].items()
    for u in m["tasks"].values()
    if u["name"] == u["class_name"]
  }
  require(len(index) == len(one["results"]) == len(two["results"]), "Different denominators")
  results = {}
  for a, b in zip(one["results"], two["results"], strict=True):
    name = a["task"]
    require(name == b["task"] and a["record"] == b["record"] and a["reward"] == b["prior"], "Paired input mismatch")
    marker, v = index[name]
    folder = data / "tasks" / name
    profile = load(folder / "tests/contract.json")
    require(profile["digest"] == v["contract"], "Study mismatch")
    r = profile["recipe"]
    cert = v["bound"]
    lo = cert["lower"]
    outcome = dict(page=marker, kind=r["family"], novel=v["novel"], group=section, contract=profile["digest"], bound=lo)
    if r["family"] == "recovery":
      choices = frontier(r)
      require(fingerprint(choices) == cert["key"] and len(choices) == cert["valid"], "Action space mismatch")
      outcome["uniform"] = dict(
        valid=cert["valid"],
        space=cert["total"],
        optimal=sum(cost == lo for x, cost in choices),
        median_ratio=round(median(lo / cost for x, cost in choices), 8),
      )
    outcome["expert"] = row(profile, load(folder / "solution/design.json"), lo)
    outcome["constant"] = row(profile, baseline(r), lo)
    outcome["direct"] = trace(direct, a, profile, lo)
    outcome["program"] = trace(written, b, profile, lo)
    results[name] = outcome
  return results, dict(direct=two["control"], program=compare["run"])


def main(w, out, pin):
  meta = load(w / "model-pin.json")
  require(
    file_sha(w / "model-pin.json") == pin
    and meta["dataset"] == file_sha(w / "dataset.json")
    and load(w / "dataset.json")["measure"] == file_sha(w / "measure.json"),
    "Source drift",
  )
  for key, signature in meta["commands"].items():
    require(file_sha(ROOT / key) == signature, "Instrument changed")
  records = {}
  groups = defaultdict(list)
  runs = {}
  for split, tag in [("reserve", "first"), ("dev", "dev")]:
    data = load(w / "measure.json")["stages"][split]
    entries, runs[split] = audit(w, tag, split, meta["tracks"][split], data)
    require(set(entries).isdisjoint(records), "Overlapping physical dossiers")
    records.update(entries)
    for case in entries.values():
      for k in ("all", split, "kind-" + case["kind"], split + "-" + case["kind"], "new" if case["novel"] else "known"):
        groups[k].append(case)
      if case["novel"]:
        groups[split + "-new"].append(case)
  summary = {k: stats(g) for k, g in groups.items()}
  coverage = {k: dict(sum((Counter(y["uniform"]) for y in g if "uniform" in y), Counter())) for k, g in groups.items()}
  for v in coverage.values():
    v.pop("median_ratio", None)
  report = dict(
    tool=file_sha(Path(__file__)),
    version="texsys.declarations.policies/1",
    pin=pin,
    runs=runs,
    all_actions=coverage,
    results=records,
    metrics=summary,
  )
  require(not out.exists(), "Preserve the first ruling")
  write(out, report)
  for k in ["dev", "reserve", "reserve-new", "kind-recovery", "reserve-recovery", "reserve-reserve"]:
    if k not in summary:
      continue
    row = summary[k]
    print(k, row["classes"], [(m, v["passed"], v["at_bound"], v["median_ratio"]) for m, v in row["policies"].items()])
  print(file_sha(out))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("pin")
  a = p.parse_args()
  main(a.work.resolve(), a.out.resolve(), a.pin)
