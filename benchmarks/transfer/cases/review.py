"""Recheck raw provenance, adversarial controls, model attempts, throughput and independent quality."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from seal import stock, local, load, check, file_sha, trusted, snapshot, prior, DEV, BEFORE, SHIFT, MODEL  # noqa: E402
from policies import baseline  # noqa: E402
import pace  # noqa: E402
from scored_runs import cohort  # noqa: E402
from enriched import engine, verify_controls  # noqa: E402

sys.path.append(str(HERE.parent / "intake"))
from shipment import pack  # noqa: E402

FROZEN = "sha256:14b11af091bf2cc7f88dec0efdcd65bc051b6c4aebb5c499bb11d85a47f4599a"
FIRST = "sha256:241b1f12121356f90463906e2f173e98849d8640112fc4ec1fb750171090ba99"
SETTINGS = {
  "dev": ("dev-a", "dev", DEV, BEFORE, "ch-a", SHIFT),
  "first": (
    "first",
    "reserve",
    FIRST,
    "sha256:2f39e2f50eb854a87af781023cb22d0c4af2cb2ef89f428015ac4d31094bca5f",
    "ch-first",
    "sha256:31433d0879a0de3f3c3bc5c9b86cfacc86e1366e936b16d10373631500229ecd",
  ),
}


def opened(work, group):
  folder, split, release, old, mutations, key = SETTINGS[group]
  prior(work, split, old)
  root = snapshot(work, folder, split, release)
  test = work / (mutations + ".json")
  report = load(root / "report.json")
  identified = {k for k, v in report["subjects"].items() if v["stage"] != "input"}
  doc = load(test)
  check(
    doc["version"] == file_sha(HERE / "challenge_stock.py")
    and file_sha(test) == key
    and doc["snapshot"] == release
    and doc["measurements"].keys() == identified,
    "Wrong change audit",
  )
  check(
    all(
      v["status"] in ("same", "ok", "updated", "unavailable") for r in doc["measurements"].values() for v in r.values()
    ),
    "Change regression",
  )
  return root, report


def policies(r, controls):
  primary = baseline(r, controls["control"])
  paths = {name: dict(plan=policy["plan"]) for name, policy in controls["fixed"]["policies"].items()}
  return dict(**primary, **paths)


def time_study(root, group, details, trained):
  workload = pace.train(pace.tasks(root)) if group == "first" else trained
  grades = {}
  for key, series in details["actions"].items():
    bound = workload["optima"][key]
    check(series["oracle"]["value"] == bound, "Pace oracle drift")
    grades[key] = {kind: pace.grade(event["status"], event["value"], bound) for kind, event in series.items()}
  for name, rule in trained["policies"].items():
    records = [a[name] for a in details["actions"].values()]
    ok = sum(
      r["status"] == "pass"
      and (not rule.get("limit_ms") or r["value"] <= rule["limit_ms"])
      and workload["optima"][k] * 100 >= r["value"] * rule.get("threshold_pct", 0)
      for k, row in details["actions"].items()
      for r in [row[name]]
    )
    if group == "dev":
      check(ok == rule["hits"], "Changed fixed control")
    check(all(r["status"] != "pass" or r["value"] == rule["ms"] for r in records), "Timing differs")
    check(ok <= workload["policies"].get(name, {}).get("hits", 0), "Exceeded independently calculated ceiling")
    print(group, name, ok, workload["policies"].get(name, {}).get("hits", 0))
  return dict(takt_ms=pace.LIMIT_MS, post_hoc_envelope=workload, analysis=grades)


def main(work, out):
  check(not out.exists(), "Use a new output directory")
  settings = trusted(work, FROZEN)
  groups = {}
  probes = []
  production = {}
  forms = set()
  for group in SETTINGS:
    root, report = opened(work, group)
    packets = {
      k: load(root / "parts" / meta["source"] / "packet.json")
      for k, meta in report["tasks"].items()
      if k == meta["representative"]
    }
    info = dict(freeze=FROZEN, policy=file_sha(HERE / "policies.py"), fit=settings["control"])
    data, cases = cohort(
      work / "agent",
      out,
      group,
      root / "harbor/primary",
      MODEL,
      packets,
      stock.survey.judge,
      lambda r: policies(r, settings),
      info,
    )
    adapter = data["parents"]["program"]
    check(
      adapter["adapter"] == file_sha(HERE / "instrument.py")
      and adapter["instrument"] == file_sha(HERE.parent / "compute/Containerfile"),
      "Program instrument changed",
    )
    groups[group] = data
    probes.extend(cases)
    forms_here = {r["form"] for r in report["tasks"].values()}
    overlap = len(forms_here & forms)
    forms.update(forms_here)
    production[group] = dict(
      raw=load(root / "summary.json"),
      retained=len(forms_here) - overlap,
      overlap=overlap,
      pace=time_study(root, group, data, settings["fixed"]),
    )
    items = list(data["actions"].values())
    print(
      group,
      len(items),
      [
        (k, sum(v[k]["rewards"]["reward"] for v in items), sum(v[k]["rewards"]["at_bound"] for v in items))
        for k in items[0]
      ],
      flush=True,
    )
  print("standalone", len(probes), flush=True)
  assessment = verify_controls(probes)
  for group in SETTINGS:
    opened(work, group)
  trusted(work, FROZEN)
  delivery = pack(out / "harbor", out / "texsys-harbor-v11.tar.gz")
  traces = pack(work / "agent", out / "transfer11-model.tar.gz")
  record = dict(
    format="texsys.imaging.review/1",
    original=SETTINGS,
    freeze=FROZEN,
    program=file_sha(Path(__file__)),
    engine=engine(),
    standalone=assessment,
    groups=groups,
    production=production,
    classes=len(forms),
    delivery=delivery,
    traces=traces,
  )
  local.write(out / "campaign.json", record)
  print(assessment, delivery, traces, file_sha(out / "campaign.json"))


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("work", type=Path)
  cli.add_argument("out", type=Path)
  args = cli.parse_args()
  main(args.work.resolve(), args.out.resolve())
