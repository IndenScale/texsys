"""Regrade paired, counterbalanced A B B A runs, bound by engineering input instead of opaque task id."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from run_study import service, lots, raw, DEV, check, fingerprint, seal, write, load  # noqa:E402
import observation as active  # noqa:E402
import program  # noqa:E402

PRE = ["dev-02", "sha256:388b8d3f58fa6d367217de78c8d01e6bbfd22762fe176449480b2444f76d7332"]
CONFIG = {"initial": (PRE, ("preview-agent", "dev")), "revision": (DEV, ("agent", "dev"))}
STAGES = ("direct", "program")


def checked(path, pin):
  receipt = load(path / "receipt.json")
  header = receipt["body"]
  check(
    receipt["content"] == pin == fingerprint(header)
    and raw.identity(path / "projection") == header["projection"]
    and raw.identity(path / "batch/release") == header["batch"]
    and seal(path / "timing.json") == receipt["timing"],
    "Changed batch",
  )
  return path / "batch/release/harbor/primary"


def pairs(home, parameters, label):
  (folder, pin), (sub, group) = parameters
  data = checked(home / folder, pin)
  runs = []
  for name, tag in ((sub, group), ("repetition", label)):
    prior, meta = lots.scored_runs.traces(home / name, tag, data, lots.MODEL)
    rows = {}
    for interface in STAGES:
      src, results = prior[interface]
      d = load(src / "run.json")
      protocol = d["policy" if interface == "program" else "protocol"]
      use_code = interface == "program"
      check(
        protocol == (program.POLICY if use_code else program.base.PROTOCOL)
        and d["runner"] == seal(Path(program.__file__ if use_code else program.base.__file__)),
        "Protocol or runner changed",
      )
      for pos, (key, r) in enumerate(results.items()):
        task = data / "tasks" / key
        record = load(task / "environment/public/record.json")
        profile = load(task / "tests/contract.json")
        cert = load(task / "tests/certificate.json")
        body = (task / "instruction.md").read_text()
        check(
          profile["digest"] == record["contract"] and profile == load(task / "environment/public/contract.json"),
          "Contract mismatch",
        )
        group_id = active.fingerprint(active.view(record, body, key))
        if interface == "direct":
          check(group_id not in rows, "Repeated engineering input")
          rows[group_id] = dict(
            name=key, position=pos, profile=profile, cert=cert, record=record, body=body, records={}
          )
        else:
          check(rows[group_id]["name"] == key, "Unpaired task")
        turns = active.prompt_chain(d["model"], protocol, record, body, src, r)
        candidate, hard, grade, trace = lots.scored_runs.submission(service.judge, task, profile, cert, r, src)
        rows[group_id]["records"][interface] = dict(
          request=turns[0]["request"],
          response=turns[0]["response"],
          chain=fingerprint(turns),
          turns=len(turns),
          syntax=sum(str(t.get("error", "")).startswith("SyntaxError") for t in turns),
          submitted=trace["original_index"],
          result=lots.scored_runs.tagged(hard, grade),
          candidate=candidate,
        )
    runs.append((rows, meta))
  (first, base), (repeat, extra) = runs
  check(first.keys() == repeat.keys(), "Repeated dataset changed")
  check(base["program"]["image"] == extra["program"]["image"], "Math interpreter changed")
  return first, repeat, [base, extra]


def essential(result):
  return {k: v for k, v in result.items() if k not in {"decision", "merit"}}


def compare(home):
  a, ar, m1 = pairs(home, CONFIG["initial"], "initial")
  b, br, m2 = pairs(home, CONFIG["revision"], "revision")
  check(a.keys() == b.keys(), "Different physical problem")
  check(len({r["program"]["image"] for r in m1 + m2}) == 1, "Instrument drift")
  tests = {}
  totals = Counter()
  reasons = {s: {k: Counter() for k in STAGES} for s in CONFIG}
  for k in sorted(a):
    x, y = a[k], b[k]
    changes = sorted(key for key in x["record"] if x["record"][key] != y["record"][key])
    check(
      changes == ["code", "contract", "origin", "subject"]
      and x["body"].splitlines()[1:] == y["body"].splitlines()[1:]
      and x["profile"]["recipe"] == y["profile"]["recipe"]
      and x["profile"]["runtime"] == y["profile"]["runtime"],
      "Not a metadata comparison",
    )
    row = dict(fields=changes, comparison={})
    for stamp, twin, again, other in (("initial", x, ar[k], y), ("revision", y, br[k], x)):
      row[stamp] = dict(name=twin["name"], position=twin["position"], records={})
      for mode in STAGES:
        before = twin["records"][mode]
        after = again["records"][mode]
        hard, grade = service.judge(other["profile"], other["cert"], before["candidate"])
        cross = lots.scored_runs.tagged(hard, grade)
        check(essential(cross) == essential(before["result"]), "Verdict changed under source rebinding")
        identical = before == after
        out = row[stamp]["records"][mode] = dict(
          **before, repeat_identical=identical, repeat=after["chain"], cross=cross["decision"]
        )
        t = reasons[stamp][mode]
        t.update(
          dict(
            designs=1,
            submitted=int(before["submitted"] is not None),
            passed=int(hard["reward"]),
            optimal=grade["rewards"]["at_bound"],
            syntax=before["syntax"],
            turns=before["turns"],
          )
        )
        t.update(before["result"]["failed"])
        totals.update(
          dict(repeated=1, identical=int(identical), cross_checked=1, turns_checked=out["turns"] + after["turns"])
        )
    for mode in STAGES:
      left, right = (u["records"][mode] for u in (x, y))
      diff = {field: left[field] != right[field] for field in ("request", "response", "candidate")}
      diff["hard"] = left["result"]["status"] != right["result"]["status"]
      row["comparison"][mode] = diff
      totals.update({"different_" + field: int(value) for field, value in diff.items()})
      totals["pairs"] += 1
    tests[k] = row
  return dict(
    format="texsys.trace.stability/1",
    engine=lots.programs(service, [Path(__file__), Path(active.__file__)]),
    sets=CONFIG,
    runs=dict(initial=m1, revision=m2),
    tasks=tests,
    summary=dict(totals),
    metrics=reasons,
    analysis="post-hoc",
  )


def emit(home):
  doc = compare(home)
  paths = {"preview-agent": "transfer16-original", "repetition": "transfer16-repeat", "dev-02": "transfer16-prototype"}
  with TemporaryDirectory(dir=home) as tmp:
    files = {}
    for source, stem in paths.items():
      name = stem + ".tar.gz"
      files[name] = lots.pack(home / source, Path(tmp) / name)
      target = home / name
      if target.exists():
        check(seal(target) == files[name]["archive"], "Changed archive")
      else:
        (Path(tmp) / name).rename(target)
    doc["archives"] = files
  path = home / "stability.json"
  if path.exists():
    check(fingerprint(load(path)) == fingerprint(doc), "Trace mismatch")
  else:
    write(path, doc)
  print(seal(path), doc["summary"])
  print(doc["metrics"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  a = p.parse_args()
  emit(a.home.resolve())
