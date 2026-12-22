"""Bind the original declaration-only results and metered duty experiments to the same release snapshots."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
POWER = HERE.parents[2] / "tools/environment_factory/power_runs"
sys.path[:0] = [str(HERE), str(POWER)]
import before  # noqa:E402
from before import file_sha as seal, load, check, save, fingerprint, factory  # noqa:E402
import electric as driver  # noqa:E402
from power_paths import grouped, source_batch  # noqa:E402

HISTORY = dict(
  dev="sha256:a54a2c5947626609e0c3a73f21c8902a996bc91a1a4991a5a4136db129df25df",
  first="sha256:9a1ecb0d57b6ba37275fff4faaa0a79dc766ec2cd50928f6378892c34810fe33",
  second="sha256:b15f230feb4a89494ade05edfca169f1a68ff431f44275b51b49a16cf7a4fe5e",
)
SOURCES = "sha256:4b109c6a9be34c86a52708181c39b2d4fbc2f1392f1f8cf3756645bc68dd6dbd"
RATING = "sha256:6073688be1d9c04073176ef62940d761087f0da7350d784a30caacde7c25a2ff"
CALIBRATION = "sha256:3c1f0493ae274ce59c704086f5e06b77bc49d2cbe2f07018a9e81217828e40ad"


def read(path):
  return load(path, max_bytes=96 * 1024**2)


def population(work, step):
  receipted = work / "reception-all.json"
  check(seal(receipted) == SOURCES and read(receipted)["selection"] == before.PANEL, "Missing input receipt")
  groups = before.bound(work)
  records = work / "earlier" / (step + "-pins.json")
  check(seal(records) == HISTORY[step], "Different previous judgments")
  old = read(records)
  check(
    old["method"] == seal(Path(before.__file__)) and old["roster"] == before.PANEL and old["tool"] == before.ENTRY,
    "Historical release drift",
  )
  chosen = {k: v for k, v in groups.items() if v["split"] == step}
  check(chosen.keys() == old["records"].keys(), "Split changed")
  return {k: (v, old["records"][k], read(receipted)["records"][k]) for k, v in chosen.items()}


def prior(work, code, row):
  meta, existing, pin = row
  source = before.materials(work, code, meta)
  check(
    existing["manifest"] == pin["digest"] == seal(work / "receipts" / (code + ".json"))
    and pin["cost"] == seal(work / "cost" / (code + ".json")),
    "Changed release material",
  )
  if not meta["subjects"]:
    return source, {}, None
  old = work / "earlier" / code
  release = work / "earlier" / (code + ".json")
  check(
    seal(release) == existing["result"] and read(release)["receipt"] == existing["receipt"], "Different prior results"
  )
  record = factory.trusted(old, existing["receipt"])
  factory.derive.validate_source(source, read(record / "plan.json"))
  report = read(record / "report.json")
  check(report["summary"] == read(release)["summary"], "Invalid prior assessment")
  subjects = {g["source"]: g for g in report["groups"].values()}
  check(subjects.keys() == meta["subjects"].keys(), "Changed prior inputs")
  return source, subjects, report["summary"]


def extract_identity(src, title):
  # Describe hardware explicitly declared on the record, separately from both release and problem identities.
  origin = title.split("/")
  producer = origin[-2].casefold()
  if not src.exists():
    return dict(producer=producer)
  try:
    obj = read(src)
  except (ValueError, UnicodeError, RecursionError):
    return dict(producer=producer)
  if type(obj) is not dict:
    return dict(producer=producer)
  info = dict(producer=producer, profile=seal(src))
  for k in [
    "system_name",
    "system_type",
    "host_processor_model_name",
    "accelerator_model_name",
    "accelerators_per_node",
    "number_of_nodes",
  ]:
    val = obj.get(k)
    if type(val) in (str, int) and str(val).strip():
      info[k] = " ".join(str(val).split())[:512]
  if "system_name" in info:
    info["identity"] = fingerprint([producer, info["system_name"].casefold()])
  fields = ("number_of_nodes", "host_processor_model_name", "accelerator_model_name", "accelerators_per_node")
  if all(k in info for k in fields):
    info["composition"] = fingerprint([info[k].casefold() for k in fields])
  return info


def breakdown(out, src, meta, previous, driver):
  summary = read(out / "projection/report.json")
  spent = read(out / "timing.json")
  details = read(out / "batch/release/report.json") if (out / "batch").exists() else {}
  times = read(out / "batch/timing.json") if details else {}
  records = {}
  for key, item in sorted(meta["subjects"].items()):
    label = grouped.name(key)
    old = previous[key]
    assessment = summary["sources"][label]
    entry = read(out / "projection/sources" / (source_batch.key(label) + ".json"))
    detail = entry.get("audit", {})
    ident = extract_identity(src / key / "system.json", item["path"])
    row = records[key] = dict(
      subject=item["path"],
      source=assessment["raw"],
      identity=ident,
      inputs=len(item["files"]),
      runs=item["samples"],
      prior={x: old[x] for x in ("admission", "issues", "observed", "solved", "verified")},
      admission=assessment["admission"],
      current=assessment["status"],
      reason=assessment.get("blocker"),
      issues=detail.get("blockers", {}),
      examined=detail.get("runs", 0),
      ready=detail.get("ready", 0),
      roles=detail.get("roles", []),
      series=detail.get("series", 0),
      readings=detail.get("readings", 0),
      trace_ids=sorted(detail.get("links", {})),
      extract_ms=spent["sources"][label]["ms"],
      report=fingerprint(detail),
      product_release=False,
    )
    check(
      row["current"] != "error" and row["runs"] >= row["examined"] >= row["ready"],
      "Source or count error " + str(row["reason"]),
    )
    if detail:
      check(
        sum(len(r["members"]) for r in detail["reports"].values()) + 1 == row["inputs"]
        and row["runs"] == row["examined"],
        "Unaccounted member",
      )
      values = [m for r in detail["reports"].values() for m in r["members"].values() if "measurements" in m]
      row.update(
        decoded_members=len(values),
        energy_nj=sum(v["energy_nj"] for v in values),
        upward_nj=sum(v["upward_nj"] for v in values),
      )
    if not assessment["objects"]:
      continue
    check(
      len(assessment["objects"]) == 1 and row["ready"] == row["runs"] and not row["issues"],
      "Dropped an invalid measurement",
    )
    result = assessment["objects"][0]
    case = details["subjects"][result["subject"]]
    row.update(stage=case["stage"], reason=case.get("blocker"), timing=times["measurements"][result["subject"]])
    if result["admission"] != "pass":
      continue
    reduction = detail["reduction"]
    task = result["task"]
    packet = read(out / "batch/release/parts" / result["subject"] / "packet.json")
    cert = packet["certificate"]["proof"]
    check(
      packet["profile"]["digest"] == case["contract"]
      and cert["masks"] == reduction["masks"]
      and case["metrics"]["single_false_positive"] == reduction["peak_only_excess"],
      "Invalid reduction",
    )
    check(driver.proof.prove(packet["profile"]["recipe"], cert) == case["metrics"]["value"], "Quality witness drift")
    row.update(
      subject_id=result["subject"],
      task=task,
      representative=details["tasks"][task]["representative"],
      contract=case["contract"],
      form=result["form"],
      observation=case["observation"],
      controls=case["controls"],
      measurement=case["metrics"],
      selected=reduction["selected"],
      pairs=reduction["pairs"],
      accepted_pairs=reduction["accepted_pairs"],
      certificate=packet["certificate"]["digest"],
    )
  check(
    len(records) == summary["files"] and sum("task" in row for row in records.values()) == summary["tasks"],
    "Incomplete results",
  )
  return records, dict(
    total_ms=spent["total_ms"],
    scan_ms=spent["scan_ms"],
    batch_ms=times.get("total_ms"),
    pack_ms=times.get("harbor_ms"),
    human_seconds=None,
  )


def counts(items):
  accepted = [i for i in items if i["current"] == "pass"]
  check(all(i.get("task") for i in accepted), "Missing validated task")

  def unique(k, scope):
    return len({i["identity"][k] for i in scope if k in i["identity"]})

  return dict(
    groups=len(items),
    files=sum(i["inputs"] for i in items),
    runs=sum(i["runs"] for i in items),
    examined=sum(i["examined"] for i in items),
    ready=sum(i["ready"] for i in items),
    valid_duties=sum(i["series"] for i in items),
    prior=sum(i["prior"]["verified"] for i in items),
    observed=sum(i.get("stage") in {"observed", "compiled", "solved", "verified"} for i in items),
    compiled=sum(i.get("stage") in {"compiled", "solved", "verified"} for i in items),
    solved=sum(i.get("stage") in {"solved", "verified"} for i in items),
    verified=len(accepted),
    additional=sum(not i["prior"]["verified"] for i in accepted),
    published=len({i["form"] for i in accepted}),
    bundles=sum(i["task"] == i["representative"] for i in accepted),
    identities=unique("identity", items),
    admitted_identities=unique("identity", accepted),
    profiles=unique("profile", items),
    suppliers=unique("producer", items),
    admitted_suppliers=unique("producer", accepted),
    compositions=unique("composition", items),
    admitted_compositions=unique("composition", accepted),
    datacenter=sum(i["identity"].get("system_type", "").casefold() == "datacenter" for i in items),
    accepted_datacenter=sum(i["identity"].get("system_type", "").casefold() == "datacenter" for i in accepted),
    accepted_roles=dict(Counter(i["identity"].get("system_type", "unspecified").casefold() for i in accepted)),
    blockers=dict(Counter(i["reason"] for i in items if i["reason"])),
    decisions=dict(Counter(i["current"] for i in items)),
    samples=sum(i["readings"] for i in accepted),
    pairs=sum(i["pairs"] for i in accepted),
    peak_only_excess=sum(i["measurement"]["single_false_positive"] for i in accepted),
    peak_only_changes=sum(i["measurement"]["single_optimum_lost"] for i in accepted),
    recovered=sum(i["measurement"]["single_value"] < i["measurement"]["value"] for i in accepted),
    reuse=len(accepted),
    special_cases=0,
  )


def evaluate(work, phase, dest, driver=driver, pin=RATING, sign=None):
  check(fingerprint(source_batch.freeze(driver)) == pin, "Wrong analysis version")
  groups = population(work, phase)
  dest.mkdir(exist_ok=True, parents=True)
  output = {}
  for code, row in groups.items():
    meta, existing, receipt = row
    raw, previous, old = prior(work, code, row)
    record = output[code] = dict(prior=existing, materials=receipt, baseline=old, groups={})
    if not meta["subjects"]:
      continue
    out = dest / code
    if not out.exists():
      grouped.build(driver, raw, out, pin)
    token = read(out / "receipt.json")["content"]
    grouped.trusted(driver, raw, out, token)
    with TemporaryDirectory(dir=dest) as tmp:
      fresh = grouped.build(driver, raw, Path(tmp) / "cold", pin)
      check(fresh["content"] == token, "Changed cold replay")
    ledger, timing = breakdown(out, raw, meta, previous, driver)
    facts = counts(list(ledger.values()))
    check(
      facts["groups"] == receipt["scopes"] and facts["runs"] == receipt["runs"] and facts["files"] == receipt["files"],
      "Wrong denominator",
    )
    record.update(
      groups=ledger,
      summary=facts,
      timing=timing,
      content=token,
      seal=seal(out / "receipt.json"),
      cold_equal=True,
      raw_report=seal(out / "projection/report.json"),
    )
    print(code, facts["groups"], facts["verified"], facts["blockers"], flush=True)
  items = [s for v in output.values() for s in v["groups"].values()]
  result = dict(
    format="texsys.measurement.study/1",
    split=phase,
    previous=HISTORY[phase],
    method=seal(Path(__file__)),
    sources=SOURCES,
    registration=sign,
    engine=pin,
    summary=counts(items),
    raw_declarations=sum(v[0]["system_count"] for v in groups.values()),
    releases=output,
  )
  check(population(work, phase) == groups, "Inputs changed")
  stamp = save(dest / "study.json", result)
  print(stamp, result["summary"])


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("name")
  opt = parser.parse_args()
  root = opt.home.resolve()
  evaluate(root, "dev", root / opt.name)
