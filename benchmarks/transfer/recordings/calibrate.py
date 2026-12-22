"""Check native time steps against the exact admissible set in each bounded assessment."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/recordings")]
import bank  # noqa: E402
from record_paths import local, source_batch, check, fingerprint  # noqa: E402
from containers import visit  # noqa: E402
import meters  # noqa: E402
import cadence  # noqa: E402
import native_replay as ref  # noqa: E402
import separation  # noqa: E402

load = local.load


def source_duties(member, record):
  payload = record["body"]
  evidence = payload["trace"]["evidence"]
  if payload["trace"]["mode"] == "prior":
    f = payload["observed"]
    first = dict(kind=f["kind"], step_s=f["step_s"], duty_w=f["scenarios"][0])
    _, _, rows = separation.streams(member.file.read_bytes(), first, evidence["prior"])
    yield (rows.reshape(-1), list(range(0, rows.size, rows.shape[1])), first["step_s"], "native", 0), payload["channel"]
    return
  entries = meters.workbook(member.file)[0] if member.kind == "workbook" else meters.read_csv(member.file)
  for x in entries:
    label = "s" + str(x.details.get("sheet", 0)) + "c" + str(x.column)
    try:
      _, starts, meta = cadence.raster(x)
    except local.Outside:
      continue
    yield (x.values, starts, meta["clock_s"], meta["rule"], meta["added_j"]), label


def verify_one(root, section, token, data):
  profile = local.load(root / "batch/release/parts" / section["subject"] / "packet.json")
  contract = profile["profile"]
  ticket = profile["certificate"]["proof"]
  check(token["body"]["observed"] == contract["recipe"]["observed"], "Unbound source replay")
  values, lines, step, mode, surplus = data
  full = ref.frontier(values, lines, step, contract["recipe"]["study"])
  original = list(int(s, 16) for s in ticket["masks"])
  native = list(int(s, 16) for s in full["masks"])
  accepted = sum((a & ~b).bit_count() for a, b in zip(original, native, strict=True))
  excluded = sum((b & ~a).bit_count() for a, b in zip(original, native, strict=True))
  check(
    not accepted and (mode == "minute_maximum" or not excluded) and full["optimum"] <= ticket["value"],
    "Unexplained transfer discrepancy",
  )
  check(
    ticket["feasible"] + excluded == full["feasible"] and (mode == "minute_maximum" or surplus == 0),
    "Replay count mismatch",
  )
  return dict(
    contract=contract["digest"],
    source=token["source"],
    mode=mode,
    step_s=step,
    added_j=surplus,
    prior_value=ticket["value"],
    prior_feasible=ticket["feasible"],
    unsupported_accepts=accepted,
    conservative_exclusions=excluded,
    full=full,
  )


def analyze(root, raw, path, docs):
  expected = {doc["file"]: (doc, load(root / "projection/data" / doc["file"])) for doc in docs}
  results = {}

  def search(members):
    for m in members:
      entries = {
        k: (v, w) for k, (v, w) in expected.items() if w["body"]["path"] == m.key and w["body"]["item"] == m.seal
      }
      if not entries:
        continue
      _, first = next(iter(entries.values()))
      registry = {w["body"]["channel"]: k for k, (v, w) in entries.items()}
      for data, channel in source_duties(m, first):
        if channel not in registry:
          continue
        k = registry[channel]
        doc, body = entries[k]
        check(k not in results, "Repeated source observation")
        results[k] = verify_one(root, doc, body, data)

  visit(raw / path, search)
  check(results.keys() == expected.keys(), "Missing source trace")
  return results


def main(src, root, pin, target):
  check(not target.exists(), "Preserve earlier replay")
  projection = source_batch.trusted(bank, root, pin, src)
  report = load(projection / "report.json")
  result = {}
  for path, row in report["sources"].items():
    docs = [v for v in row["objects"] if v["admission"] == "pass"]
    if docs:
      check(local.file_sha(src / path) == row["raw"], "Changed snapshot")
      result.update(analyze(root, src, path, docs))
      print(len(result), flush=True)
  check(len(result) == report["tasks"], "Not all tasks replayed")
  source_batch.trusted(bank, root, pin, src)
  summary = {
    name: sum(x[name] for x in result.values())
    for name in ("unsupported_accepts", "conservative_exclusions", "prior_feasible")
  }
  summary.update(
    native=sum(x["full"]["feasible"] for x in result.values()),
    windows=sum(x["full"]["complete_windows"] for x in result.values()),
    pairs=sum(x["full"]["pairs"] for x in result.values()),
    different_optima=sum(x["prior_value"] != x["full"]["optimum"] for x in result.values()),
  )
  local.write(
    target,
    dict(
      format="texsys.rate.replay/1",
      pin=pin,
      program=local.file_sha(Path(__file__)),
      reference=local.file_sha(Path(ref.__file__)),
      admissions=fingerprint(report),
      counts=summary,
      records=result,
    ),
  )
  print(summary, local.file_sha(target))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("source", type=Path)
  p.add_argument("root", type=Path)
  p.add_argument("pin")
  p.add_argument("out", type=Path)
  a = p.parse_args()
  main(a.source.resolve(), a.root.resolve(), a.pin, a.out.resolve())
