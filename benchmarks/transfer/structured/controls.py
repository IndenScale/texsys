"""Falsification controls. These inputs test the importer and are never distribution samples."""

from __future__ import annotations
from pathlib import Path
import json
import sys
import argparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "tools/environment_factory"), str(ROOT / "src")]

from system_records import Frame, Unresolved, materialize  # noqa: E402
from intake import encode, digest, file_sha, write  # noqa: E402
from publish_systems import freeze  # noqa: E402
from issue import issue  # noqa: E402
from texsys.environments.verify import evaluate  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from tempfile import TemporaryDirectory  # noqa: E402


def cases():
  valid = dict(
    submitter="Test",
    system_name="Reference",
    status="Available cloud",
    number_of_nodes=8,
    host_processors_per_node="2",
    accelerators_per_node=4,
    host_processor_model_name="CPU 1440",
    accelerator_model_name="Maker X9900",
  )

  def row(d):
    return b":::SYSJSON " + encode(d) + b"\n"

  def bundle(observation=valid, invocation=b"++ srun -N1 -n1 mlperf-sysjson.sh", count=8, hosts="node[01-08]"):
    text = row(observation)
    return b"".join(
      [
        f":::DLPAL env 561 {count} {hosts} h x\n".encode(),
        invocation + b"\n",
        b"+ echo '" + text.rstrip(b"\n") + b"'\n",
        text,
      ]
    )

  raw = encode(valid)
  yield "self_declaration", raw, None, "no_log"
  yield "actual_lines", raw, row(valid), "exact"
  yield "observational_echo_only", raw, b"+ echo '" + row(valid).rstrip() + b"'\n", "no_observation"
  yield "empty_prefix", raw, b"", "no_observation"
  yield "same_numbers_as_text", encode(dict(valid, number_of_nodes="8")), row(valid), "exact"
  yield "key_order", json.dumps(dict(reversed(list(valid.items())))).encode(), row(valid), "exact"
  yield "same_device_different_words", raw, row(dict(valid, accelerator_model_name="X9900")), "alias_pending"
  for name, token in [
    ("leading_zero", "08"),
    ("zero", 0),
    ("float", 8.0),
    ("negative", -2),
    ("null", None),
    ("boolean", True),
    ("range", "8-9"),
    ("decimal", "8.0"),
    ("cut", "<8"),
    ("optional", "up to 8"),
    ("unicode", "８"),
    ("list", [8]),
    ("large", 1_000_001),
  ]:
    for col in ("number_of_nodes", "host_processors_per_node", "accelerators_per_node"):
      yield f"{col}:{name}", encode({**valid, col: token}), None, "blocked"
  for key in valid:
    yield "missing:" + key, encode({k: v for k, v in valid.items() if k != key}), None, "blocked"
    yield "duplicate:" + key, raw[:-1] + b', "' + key.encode() + b'": 8}', None, "syntax"
  for total in (
    "total_gpus",
    "number_of_accelerators",
    "aggregate_packages",
    "accelerator_count_total",
    "total_accelerators",
  ):
    yield "sum:" + total, encode({**valid, total: 32}), None, "no_log"
    yield "contradictory_count:" + total, encode({**valid, total: 31}), None, "blocked"
    yield "contradictory_log:" + total, raw, row({**valid, total: 31}), "count_conflict"
  for key in ("node_types", "accelerator_types", "partitions", "subsystems"):
    yield "mixture:" + key, encode({**valid, key: [1, 2]}), None, "blocked"
    yield "logged_mixture:" + key, raw, row({**valid, key: [1, 2]}), "mixture"
  for n, word in enumerate(
    [
      "MIG",
      "up to",
      "logical",
      "virtual",
      "slices",
      "fractional",
      "partitioned",
      "shared",
      "simulated",
      "emulated",
      "mixed",
      "or Y3",
      "+ Y4",
      "/Y4",
      "X1 and",
      "optional",
      "peak",
      "vGPU",
      "maximum",
      "unknown",
      "planned",
      "MIG-1g.10gb",
      "2x or 3x",
      "at most",
      "X1+Y2",
      "estimated",
      "on request",
      "proposed",
      "≥3",
      "≤4",
      "x 8",
      "4x",
      "GPU ＋ Y4",
      "~3",
    ]
  ):
    yield "ambiguous_device" + str(n), encode({**valid, "accelerator_model_name": "Test X330 " + word}), None, "blocked"
  for col in ("number_of_nodes", "host_processors_per_node", "accelerators_per_node"):
    yield "mismatch:" + col, raw, row({**valid, col: 7}), "count_conflict"
    yield "second_record:" + col, raw, row(valid) + row({**valid, col: 7}), "count_conflict"
  for col in ("host_processor_model_name", "accelerator_model_name"):
    yield "wrong_device:" + col, raw, row({**valid, col: "Other Z244"}), "model_conflict"
  yield "header_disagrees", raw, b":::DLPAL env 350 3 node[1-3] p\n", "allocation_conflict"
  yield "header_alone", raw, b":::DLPAL env 350 8 node[1-8] p\n", "no_observation"
  yield "header_with_missing_log", raw, b":::DLPAL env 350 8 node[1-8] p\n:::SYSJSON {}\n", "unknown"
  yield "wrong_optional_count", raw, row(dict(valid, total_accelerators=False)), "unknown"
  yield "missing_model_in_probe", raw, row(dict(valid, accelerator_model_name=None)), "unknown"
  yield "invalid_census", raw, bundle(count=7), "allocation_conflict"
  yield "duplicated_hosts", raw, bundle(hosts="node[1-7],node1"), "allocation_conflict"
  yield "mismatched_allocation", raw, bundle(count=3, hosts="node[1-3]"), "allocation_conflict"
  observed = dict(valid, number_of_nodes=1)
  yield "single_node", raw, bundle(observed), "local_scope"
  yield "mismatched_machine", raw, bundle(dict(observed, host_processor_model_name="CPU 1410")), "model_conflict"
  yield "single_node_devices", raw, bundle(dict(observed, accelerators_per_node=12)), "count_conflict"
  yield "unknown_block", raw, bundle(observed, invocation=b"++ srun -N1 -n1 other"), "count_conflict"
  yield "single_without_allocation", raw, bundle(observed).split(b"\n", 1)[1], "count_conflict"
  yield "double_probe", raw, bundle(observed, invocation=b"++ srun -N2 -n2 mlperf-sysjson.sh"), "count_conflict"
  yield "trailing_record", raw, bundle(observed) + row(observed), "count_conflict"
  yield "malformed_log", raw, row(valid) + b":::SYSJSON {}a\n", "malformed_record"
  yield "mixed_case", raw, row(valid) + b":::SYSJSON {}\n", "unknown"
  yield "too_many_census", raw, b":::DLPAL env 350 3 node[1-3] p\n" * 102, "observation_overflow"
  yield "too_many", raw, row(valid) * 102, "observation_overflow"
  yield "duplicate_observation", raw, b':::SYSJSON {"number_of_nodes":9,"number_of_nodes":8}\n', "malformed_record"
  yield (
    "mixed_generation_same_form",
    raw.replace(b"X9900", b"X9900 F2"),
    row(dict(valid, accelerator_model_name="X9800 F2")),
    "model_conflict",
  )
  yield "retired", encode(dict(valid, status="planned")), None, "blocked"
  yield "no_object", b"[]", None, "blocked"


def main(dest):
  profile = Frame.read(HERE / "profile.toml")
  snapshot = freeze()
  results = {}
  records = {}
  accepted = {"no_log", "no_observation", "exact", "unknown", "alias_pending", "local_scope"}
  for name, source, log, want in cases():
    if name in results:
      raise ValueError("Repeated control " + name)
    try:
      decision, observations, evidence = materialize(
        profile, source, {"system": {"seal": digest(source)}, "run": {"complete": True}}, log
      )
      got = decision["comparison"]
      admitted = not decision.get("blocker")
      if admitted:
        records[name] = (observations, evidence)
    except Unresolved:
      got = "blocked"
      admitted = False
    except ValueError:
      got = "syntax"
      admitted = False
    results[name] = [want, got, want in accepted, admitted]
  changed = None
  with TemporaryDirectory() as td:
    base = Path(td)
    for index, delta in enumerate([0, 1]):
      raw = next(cases())[1]
      if delta:
        raw = raw.replace(b'"number_of_nodes":8', b'"number_of_nodes":9')
      origin = dict(seal=digest(raw), origin="test://controls", label="control")
      _, facts, evidence = materialize(profile, raw, {"system": origin, "run": None}, None)
      task = issue(base / str(index), origin, facts, evidence, digest(encode(snapshot)))
      if task["stage"] != "verified":
        raise ValueError("Unexecutable control")
    profile1, profile2 = (load(base / str(i) / "fabric/contract.json") for i in range(2))
    candidate = encode(load(base / "0/fabric/reference.json"))
    changed = [evaluate(v, candidate)["status"] for v in [profile1, profile2]]
    if profile1["digest"] == profile2["digest"] or changed != ["pass", "fail"]:
      raise ValueError("Stale design accepted")
  fail = [k for k, (a, b, s, t) in results.items() if a != b or s != t]
  record = dict(
    generator=digest(encode(snapshot)),
    controls=file_sha(Path(__file__)),
    count=len(results),
    mismatch=fail,
    false_admit=sum(not s and t for a, b, s, t in results.values()),
    false_reject=sum(s and not t for a, b, s, t in results.values()),
    results=results,
    changed=changed,
  )
  write(dest, record)
  print({k: v for k, v in record.items() if k != "results"})
  return int(bool(fail))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("dest", type=Path)
  raise SystemExit(main(p.parse_args().dest))
