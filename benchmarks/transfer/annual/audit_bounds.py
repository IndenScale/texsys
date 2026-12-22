"""Recompute all schedule relations, attack each capacity separately, and retain the original judgments."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatch_space as scan  # noqa:E402
import run_study as batch  # noqa:E402
from run_study import check, heat, read, fingerprint, file_sha, sign, disputes  # noqa:E402

POLICY = "sha256:716571352742a96776bd0c24578190f4e029808cfd89b257dc0b06bed80746c8"


def adversaries(rule):
  base = heat.service.formulation(rule)
  probes = disputes.individual(base)
  waived = heat.service.formulation(rule, pump_effect=False)
  for name in ["connection/0", "connection/1", "added_load"]:
    probes["motor/" + name] = disputes.hidden(base, waived, name)
  softened = heat.service.formulation(rule, pue_margin=False)
  probes["rounded/added_load"] = disputes.hidden(base, softened, "added_load")
  return probes


def check_response(driver, packet, design):
  rule = packet["profile"]["recipe"]
  model = heat.service.formulation(rule)
  verdict, rating = driver.judge(packet["profile"], packet["certificate"], design)
  decision = design["plan"]
  check(model.admits(decision) == bool(verdict["reward"]), "Inconsistent admission")
  check(len(verdict["checks"]) == len(model.limits) == 13, "Missing evaluation row")
  violations = []
  for term, entry in zip(model.limits, verdict["checks"], strict=True):
    check((term.slack(decision) >= 0) == (entry["status"] == "pass"), "Wrong violated row")
    if entry["status"] == "fail":
      violations.append(
        dict(
          code=term.code,
          actual=entry["actual"],
          required=entry["required"],
          relation=entry["relation"],
          unit=entry["unit"],
          objects=entry["objects"],
          name=entry["rule"],
        )
      )
  resource = heat.service.choices.dot(model.tariff, decision)
  check(rating["value"] == (resource if not violations else None), "Invalid quality")
  return dict(plan=decision, resource=resource, verdict=verdict["digest"], status=verdict["status"], limits=violations)


def review(driver, source, subject, entry):
  part = source / "parts" / subject
  observed = read(part / "observation.json")["facts"]
  rule = driver.recipe(observed)
  driver.kernel.validate(rule)
  model = heat.service.formulation(rule)
  ticket, solution = driver.proof.solve(rule)
  census = scan.compare(rule, model, ticket)
  result = dict(census=census)
  if entry["admission"] != "pass":
    check(ticket["value"] is None and entry["blocker"] == "no_feasible_configuration", "Unknown elimination")
    alternatives = disputes.repairs(model, heat.service.ABLATED)
    for variant in alternatives:
      checks, mark = driver.kernel.assess(rule, variant["plan"])
      check(
        mark is None and driver.proof.calculate(rule, {"plan": variant["plan"]}) is None, "Unattested configuration"
      )
      failed = {
        limit.code.split("/")[0] for limit, v in zip(model.limits, checks, strict=True) if v["status"] == "fail"
      }
      check(failed == set(variant["omitted"]), "Incomplete minimal repair")
    return dict(result, exceptions=alternatives)
  stats = entry["metrics"]
  check(all(census[k] == stats[k] for k in ["dispatches", "optimal", "value"]), "Previously accepted results changed")
  p = read(part / "packet.json")
  check(
    p["choices"]["reference"] == solution and fingerprint(rule) == fingerprint(p["profile"]["recipe"]),
    "Unrelated certificate",
  )
  contrasts = {}
  for key, op in adversaries(rule).items():
    if op is None:
      contrasts[key] = None
      continue
    replay = check_response(driver, p, dict(plan=op["plan"]))
    check(replay["status"] == "fail" and replay["limits"], "Invalid design slipped through")
    if not key.startswith(("rounded/", "motor/")):
      check(len(replay["limits"]) == 1 and replay["limits"][0]["code"] == key, "Spurious fault")
    contrasts[key] = dict(replay, simplified_charge=op["charged"])
  variants = {}
  base = solution["plan"]
  for i, x in enumerate(base):
    for step in [-1, 1]:
      if not 0 <= x + step <= model.upper[i]:
        continue
      variant = base.copy()
      variant[i] += step
      verdict = check_response(driver, p, dict(plan=variant))
      variants[str(i) + ("/up" if step > 0 else "/down")] = verdict["status"]
  return dict(
    result,
    signature=entry["form"],
    task=entry["task"],
    bound=stats["value"],
    counterexamples=contrasts,
    reference=solution,
    adjacent=variants,
    ablations=stats["ablations"],
    controls=entry["controls"],
  )


def report(home, phase, stamp):
  batch.method(home, POLICY)
  driver, source = batch.reopen(home, phase, stamp)
  folder = batch.basis(home, phase)
  study = read(source / "report.json")
  report = read(folder / "projection/report.json")
  records = report["sources"]["annual.xlsx"]["objects"]
  registry = read(folder / "projection/sources" / (heat.raw.key("annual.xlsx") + ".json"))["audit"]
  data = {}
  times = read(folder / "batch/timing.json")
  for link in records:
    row = link["member"]
    subject = link["subject"]
    entry = study["subjects"][subject]
    origin = registry["rows"][row]
    check(origin["member"] == driver.catalog["members"]["roster"][row]["member"], "Source member drift")
    case = dict(
      subject=subject,
      member=origin["member"],
      group=origin["group"],
      issues=origin["issues"],
      status=entry["admission"],
      stage=entry["stage"],
      blocker=entry.get("blocker"),
      observation=entry.get("observation"),
      timing=times["measurements"][subject],
    )
    if entry["stage"] != "input":
      check(not origin["issues"] and fingerprint(origin["reading"]) == case["observation"], "Changed projection")
      case.update(review(driver, source, subject, entry))
    else:
      check(case["issues"][0] == case["blocker"], "Lost exclusion")
    data[row] = case
  check(len(data) == len(records) == len(study["subjects"]), "Record gap")
  eligible = [r for r in data.values() if r["status"] == "pass"]
  bounds = [r for r in data.values() if "census" in r]
  conflicts = [r for r in bounds if r["status"] != "pass"]
  hits = [(key, t, r["bound"]) for r in eligible for key, t in r["counterexamples"].items() if t]
  changes = Counter(z for r in eligible for z in r["adjacent"].values())
  stats = dict(
    rows=len(data),
    compiled=len(bounds),
    valid=len(eligible),
    classes=len({r["signature"] for r in eligible}),
    rejected=dict(Counter(r["blocker"] for r in data.values() if r["blocker"])),
    nonexclusive=dict(Counter(s for r in data.values() for s in r["issues"])),
    shared_answers=len({fingerprint(r["reference"]) for r in eligible}),
    neighbors=dict(changes),
    qa=sum(r["controls"] for r in eligible),
    changed=dict(Counter(k for r in eligible for k, t in r["ablations"].items() if t["rejected"])),
    isolated=dict(Counter(k for k, _, _ in hits)),
    cheaper=dict(Counter(k for k, t, cost in hits if t["resource"] < cost)),
    violations=dict(Counter(t["status"] for k, t, _ in hits)),
    neighbors_dropped=dict(Counter(len(r["exceptions"][0]["omitted"]) if r["exceptions"] else 3 for r in conflicts)),
    schedule={k: sum(r["census"][k] for r in bounds) for k in ("dispatch_domain", "dispatches", "schemes", "actions")},
  )
  stats["neighbors_dropped"] = {str(k): v for k, v in stats["neighbors_dropped"].items()}
  batch.reopen(home, phase, stamp)
  return dict(
    format="texsys.annual.crosscheck/1",
    phase=phase,
    content=stamp,
    method=POLICY,
    script=file_sha(Path(__file__)),
    comparator=file_sha(Path(scan.__file__)),
    statistics=stats,
    records=data,
    work=read(folder / "timing.json"),
    batch={k: v for k, v in times.items() if k != "measurements"},
  )


if __name__ == "__main__":
  ap = ArgumentParser(description=__doc__)
  ap.add_argument("home", type=Path)
  ap.add_argument("phase", choices=batch.STAGES)
  ap.add_argument("stamp")
  a = ap.parse_args()
  root = a.home.resolve()
  result = report(root, a.phase, a.stamp)
  print(result["statistics"], sign(root / ("controls-" + a.phase + ".json"), result), flush=True)
