"""Compare only the shards with admissible output while preserving both original timeout decisions."""

from collections import defaultdict
import directories as dr
from trials import demand, identity

ORIGINAL = "sha256:6f07be3e59065a275886b12a5f10219ddf052e109956e51eabc1607b16adf8b0"
PRIMARY = "sha256:153a9e8ad2715849baa4c51823f92e7e11abf3078c0446224ae2e4bde4db1a11"
ALLOWANCE = "sha256:785903ab563b5ab6a5f8c4c643eb32cc522bb1dbda36159c210ccbb5b8564f2f"
ATTEMPT = "sha256:d34f40cb458856c4149686dc3537bfa1b1a97d813cc14495f22095b39a85c1cd"


def interrupted(block, keys):
  run = block["run"]
  demand(
    run["status"] == "error"
    and run["reason"] == "RuntimeError"
    and run["ms"] >= 3600000
    and identity(run["trace"])
    and block["results"].keys() == set(keys)
    and all(
      d["admission"] == "error" and d["issues"] == ["batch_error"] and not d["tasks"] and not d["verified"]
      for d in block["results"].values()
    ),
    "Incomplete timeout accounting",
  )


def cold(index, book):
  first = index.read(dr.SOURCE + "initial/run/dev.json", PRIMARY)
  old = index.read(dr.SOURCE + "initial/prior.json", ORIGINAL)
  expected = {n for n in book["batches"] if n.split("-")[0] in dr.PHASE["dev"]}
  demand(
    not first["complete"]
    and first["phase"] == "dev"
    and first["method"] == dr.POLICY
    and first["prior"] == ORIGINAL
    and first["population"] == old["inputs"] == dr.INPUT
    and first["shards"].keys() == expected
    and first["errors"]
    and old["receipts"].keys() == book["batches"].keys(),
    "Incomplete initial trial",
  )
  outcomes = defaultdict(list)
  outages = {}
  for name, marker in first["shards"].items():
    batch = book["batches"][name]
    raw = {k: book["groups"][k] for k in batch}
    prev = old["receipts"][name]
    receipt = index.read(dr.SOURCE + "initial/prior/" + name + ".json", prev)
    report = index.read(dr.SOURCE + "initial/run/shards/" + name + ".json", marker)
    demand(
      report["phase"] == name
      and report["prior"] == prev
      and report["policy"] == dr.POLICY
      and receipt["inputs"] == dr.INPUT
      and receipt["method"] == old["deployed"],
      "Broken original reference",
    )
    cohort = name.split("-")[0]
    if name not in first["errors"]:
      demand(report["cache"] == first["cache"], "Different input readings")
      completed = dr.validate_shard(raw, receipt, report)
      outcomes[cohort].extend((receipt["results"][k], completed[k]) for k in batch)
      continue
    demand(
      report["groups"] == sorted(batch)
      and report["error"] == first["errors"][name]
      and identity(report["trace"])
      and "rows" not in report,
      "Partial output treated as valid",
    )
    retry = dr.SOURCE + "retry/status/" + name + ".json"
    one = index.read(retry)
    two = index.read(dr.SOURCE + "retry/prior/" + name + ".json", one["repeat"])
    demand(
      one["method"] == ATTEMPT
      and one["initial"] == prev
      and one["shard"] == name
      and one["first"] == receipt["run"]
      and one["second"] == two["run"]
      and all(two[k] == receipt[k] for k in ("inputs", "code", "method"))
      and one["first"]["trace"] != one["second"]["trace"],
      "Wrong retry evidence",
    )
    interrupted(receipt, batch)
    interrupted(two, batch)
    outcomes[cohort].extend((receipt["results"][k], None) for k in batch)
    outages[name] = dict(
      n=len(batch),
      files=sum(len(v["files"]) for v in raw.values()),
      repeated=index.inputs[retry],
      first=one["first"],
      second=one["second"],
      failure=report["trace"],
    )
  result = {}
  for stage, pairs in outcomes.items():
    rows = [v for _, v in pairs if v is not None]
    result[stage] = dict(
      n=len(pairs),
      unstarted=len(pairs) - len(rows),
      original=dr.stages([a for a, b in pairs]),
      after=dr.stages(rows),
      added=sum(bool(b and b["tasks"]) and not a["tasks"] for a, b in pairs),
    )
    demand(
      result[stage]["original"]["issued"] + result[stage]["added"] == result[stage]["after"]["issued"],
      "Dropped previous task",
    )
  return (
    dict(
      source=ORIGINAL,
      dev=PRIMARY,
      wall_limit_s=3600,
      outages=outages,
      totals=result,
      shards=len(expected),
      failed=len(outages),
    ),
    first,
    old,
  )


def compare(index, book, past):
  initial, first, old = cold(index, book)
  correction = index.read(dr.SOURCE + "recovery.json", past["recovery"])
  dev = index.read(dr.SOURCE + "run/dev.json")
  revised = {k for k, v in old["receipts"].items() if past["receipts"][k] != v}
  demand(
    old == {k: v for k, v in dict(past, receipts=old["receipts"]).items() if k != "recovery"}
    and correction["format"] == "texsys.restoration/1"
    and correction["initial"] == ORIGINAL
    and correction["dev"] == PRIMARY
    and correction["initial_seconds"] == old["elapsed"]
    and revised
    == correction["updates"].keys()
    == correction["repeat_ms"].keys()
    == correction["extended"].keys()
    == initial["outages"].keys()
    and identity(correction["restorer"])
    and identity(correction["protocol"]),
    "Invalid revision",
  )
  original = {k: v for k, v in first["shards"].items() if k not in revised}
  demand(
    original == {k: v for k, v in dev["shards"].items() if k not in revised}
    and dev["cache"] == first["cache"]
    and dev["probes"] == first["probes"] + ([correction["supplemental"]] if correction["supplemental"] else []),
    "Unrelated shard was rebuilt or modified",
  )
  if correction["supplemental"]:
    token = correction["supplemental"]
    probe = index.read(dr.SOURCE + "partial/" + token[7:] + ".json", token)
    demand(
      probe["origin"] == "previously_completed"
      and probe["previous"] == PRIMARY
      and probe["seconds"] == first["elapsed"]
      and all(v == original[k] for k, v in probe["new"].items()),
      "Unexpected carryover",
    )
  policy = index.read(dr.SOURCE + "resource/method.json", ALLOWANCE)
  demand(
    policy["worker_timeout_s"] == 10800 and policy["workers"] == 2 and policy["evaluator"] == past["deployed"],
    "Unexpected worker change",
  )
  extra = {}
  for k, v in initial["outages"].items():
    current = index.read(dr.SOURCE + "resource/status/" + k + ".json", correction["extended"][k])
    token = past["receipts"][k]
    expanded = index.read(dr.SOURCE + "resource/prior/" + k + ".json", token)
    issued = index.read(dr.SOURCE + "run/shards/" + k + ".json", dev["shards"][k])
    demand(
      current["shard"] == k
      and current["prior"] == token == issued["prior"]
      and current["result"] == expanded["run"]
      and expanded["method"] == old["deployed"]
      and current["attempt"] == v["repeated"] == correction["updates"][k]
      and expanded["resource_study"] == current["method"] == ALLOWANCE
      and current["result"]["resource_study"] == policy
      and expanded["code"] == policy["launcher"]
      and current["result"]["status"] == "complete"
      and correction["repeat_ms"][k] == v["second"]["ms"]
      and issued["rows"].keys() == set(book["batches"][k]),
      "Inconsistent deadline experiment",
    )
    extra[k] = dict(
      n=v["n"],
      seconds=round(current["result"]["ms"] / 1000, 6),
      original=dr.stages(list(expanded["results"].values())),
      current=dr.stages(list(issued["rows"].values())),
    )
  return dict(
    initial=initial,
    unchanged=len(original),
    extended=extra,
    policy=ALLOWANCE,
    wall_limit_s=policy["worker_timeout_s"],
    copy_seconds=correction["copy_seconds"],
  )
