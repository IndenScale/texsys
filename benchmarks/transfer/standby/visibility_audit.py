"""Check the normalized requests against both complete original batches and their separate verdict receipts."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stability import service, lots, check, load, write, seal, active, checked, CONFIG, STAGES, essential, program  # noqa:E402
import visible_model  # noqa:E402

BASELINE = "sha256:fbd21c303f99e75dfd9b70cad164edec9e5a68bf27a9c557788912ada2fb570f"
FILES = {
  "observation.py": "26ffd3cd49e60218ca72ef76fec6aa92c2a61f5b685f2b2e3d75eb18c49152cb",
  "visible_model.py": "07bff8f0bc70ba9249452200b40095eb808c3f1c26bec6c8386be3f597e756b6",
  "standby/visible.py": "5361cb9741524c244567fbf182fd0e9ffc7bfc933eff4b0e7c6e391e5de06544",
  "standby/visibility.md": "69c96ede5877fcece13772710104194412758f1f03a36afbed8acd8f441a890c",
}


def assess(home):
  check(seal(home / "stability.json") == BASELINE, "Missing initial evidence")
  baseline = load(home / "stability.json")
  lots.check_pins(HERE.parent, {k: "sha256:" + v for k, v in FILES.items()})
  tests = {}
  metrics = {}
  detail = {}
  for name, ((label, origin), _) in CONFIG.items():
    data = checked(home / label, origin)
    root = home / "visibility" / name
    sample = load(root / "run.json")
    metrics[name] = {}
    expected_image = baseline["runs"][name][0]["program"]["image"]
    wrong = dict(
      manifest=seal(data / "dataset.toml"),
      scripts=visible_model.code_pins(service.proof),
      model=lots.MODEL["id"],
      image=expected_image,
      temperature=0,
      max_tokens=3072,
      max_turns=3,
      reverse=name == "revision",
    )
    check(all(sample[k] == v for k, v in wrong.items()), "Wrong model setup")
    detail[name] = dict(trace=seal(root / "run.json"), **wrong)
    for interface in STAGES:
      entries = sample["results"][interface]
      totals = Counter()
      check(sorted(x.name for x in (data / "tasks").iterdir()) == sorted(entries), "Missing observations")
      for key, r in entries.items():
        task = data / "tasks" / key
        record, body, link = visible_model.binding(task)
        group = link["observation"]
        check(
          baseline["tasks"][group][name]["name"] == key
          and all(r[k] == v for k, v in link.items())
          and r["task"] == key
          and r["instruction"] == program.base.digest(body.encode())
          and r["record"] == program.base.digest((active.encode(record) + "\n").encode()),
          "Wrong observed record",
        )
        raw = active.prompt_chain(
          sample["model"],
          program.POLICY if interface == "program" else program.base.PROTOCOL,
          record,
          body,
          root / interface,
          r,
        )
        check(0 < len(raw) <= sample["max_turns"], "Invalid trial count")
        for turn in raw:
          if turn["status"] == "protocol":
            continue
          part = root / interface / key / str(turn["index"])
          original = load(part / "authoritative.json")
          check(
            original["digest"] == load(part / "checks.json")["digest"]
            and active.normalize_feedback(original) == load(part / "feedback.json"),
            "Incorrect filtered feedback",
          )
        solution, hard, grade, trace = lots.scored_runs.submission(
          service.judge,
          task,
          load(task / "tests/contract.json"),
          load(task / "tests/certificate.json"),
          r,
          root / interface,
        )
        group_record = tests.setdefault(group, {}).setdefault(interface, {})
        group_record[name] = dict(
          name=key,
          submitted=trace["original_index"],
          candidate=active.fingerprint(solution),
          requests=[t["request"] for t in raw],
          responses=[t["response"] for t in raw],
          decision=lots.scored_runs.tagged(hard, grade),
        )
        totals.update(
          dict(
            asked=1,
            submitted=int(trace["original_index"] is not None),
            passed=hard["reward"],
            turns=len(raw),
            optimal=grade["rewards"]["at_bound"],
            syntax=sum(str(t.get("error", "")).startswith("SyntaxError") for t in raw),
          )
        )
      metrics[name][interface] = dict(totals)
  counts = Counter()
  for values in tests.values():
    for responses in values.values():
      a, b = responses["initial"], responses["revision"]
      flags = {key: a[key] == b[key] for key in ("candidate", "requests", "responses", "submitted")}
      flags["decision"] = essential(a["decision"]) == essential(b["decision"])
      flags["first_prompt"] = a["requests"][0] == b["requests"][0]
      flags["trace"] = flags["requests"] and flags["responses"]
      responses["equal"] = flags
      counts.update({k: int(v) for k, v in flags.items()})
      counts["pairs"] += 1
  check(counts["pairs"] == baseline["summary"]["pairs"], "Different denominator")
  return dict(
    format="texsys.observation.audit/1",
    original=BASELINE,
    inputs=detail,
    program=seal(Path(__file__)),
    files=FILES,
    measures=metrics,
    counts=dict(counts),
    tasks=tests,
  )


def archive(home):
  result = assess(home)
  with TemporaryDirectory(dir=home) as folder:
    name = "transfer16-visibility.tar.gz"
    result["archive"] = lots.pack(home / "visibility", Path(folder) / name)
    if (home / name).exists():
      check(seal(home / name) == result["archive"]["archive"], "Changed trace archive")
    else:
      (Path(folder) / name).rename(home / name)
  file = home / "visibility.json"
  if file.exists():
    check(result == load(file), "Changed measurements")
  else:
    write(file, result)
  print(seal(file), result["counts"], result["measures"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  archive(p.parse_args().home.resolve())
