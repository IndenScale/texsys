"""Reconcile original matter, per-cycle decisions and common hardware with exact, publication-independent counts."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import permutations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/travel")]
import joint  # noqa: E402
import rig  # noqa: E402
from grouping import group  # noqa: E402
from before_force import corpus  # noqa: E402
from registry import seal, check, write, load  # noqa: E402
from travel_paths import source_batch  # noqa: E402
from accumulate import ONE, MULTI  # noqa: E402

MODEL = dict(id="Qwen4-35B-A3B-oQ8e", max_tokens=3072, max_turns=3, temperature=0)
LIMITS = (0, 90, 95, 98, 100)


def view(home, fold, kind, label, pin):
  location = home / label
  if kind == "joint":
    root = joint.lots.trusted(joint, home / "sets" / fold, location, pin)
  else:
    root = source_batch.trusted(rig, location, pin, home / "originals" / fold)
  report = load(root / "report.json")
  check(not report["decisions"].get("error"), "Raw-input crash")
  release = location / "batch/release"
  return root, report, release


def packets(release):
  if not release.exists():
    return {}
  jobs = load(release / "report.json")["tasks"]
  return {k: load(release / "parts" / r["source"] / "packet.json") for k, r in jobs.items() if r["representative"] == k}


def plans():
  return list(rig.proof.domain(rig.kernel.STUDY))


def mask(packet):
  proof = packet["certificate"]["proof"]
  return int("".join(reversed(proof["masks"])), 16)


def fit(release):
  cases = packets(release)
  if not cases:
    return None
  table = [(mask(v), v["certificate"]["proof"]["value"]) for v in cases.values()]
  domain = plans()
  probes = {}
  for cutoff in LIMITS:

    def rank(k):
      choice = domain[k]
      price = rig.proof.cost(rig.kernel.STUDY, choice)
      scores = [value for bits, value in table if (bits >> k) & 1]
      hits = sum(v * 100 >= price * cutoff for v in scores)
      return -hits, -Fraction(sum(scores), price), price, k

    n, _, cost, j = min(rank(i) for i in range(len(domain)))
    probes["constant" if cutoff == 0 else "fixed" + str(cutoff)] = dict(
      plan=list(domain[j]), count=-n, threshold=cutoff, cost=cost
    )
  return dict(tasks=len(cases), tested=len(domain), policies=probes)


def alternatives(r, control):
  rules = {k: dict(plan=v["plan"]) for k, v in control["policies"].items()}
  s = r["study"]
  options = plans()
  fees = [rig.proof.cost(s, p) for p in options]
  f = r["observed"]
  # Plausible shortcuts exposed to the same evaluator, with identical tie-breaking.
  relaxations = {"spec_sheet": 6, "skip_energy": 7, "skip_recovery": 8, "ignore_order": 9}
  bounds = {k: [] for k in relaxations}
  for j, p in enumerate(options):
    tests = rig.proof.violations(f, s, p)
    for name, limit in relaxations.items():
      if not any(tests[:limit]):
        bounds[name].append((fees[j], p))
  for name, pool in bounds.items():
    rules[name] = dict(plan=list(min(pool)[1]))
  return rules


def bundle(row, root):
  success = [item for item in row["objects"] if item["admission"] == "pass"]
  if not success:
    return None
  check(len(success) == 1 and row["status"] == "pass", "Expected one equipment problem")
  return load(root / "parts" / success[0]["subject"] / "packet.json")


def analyze(home, fold, settings, checklist):
  groups, inventory = corpus(home, checklist["capture"])
  selected = {k: v for k, v in groups["selected"].items() if v["fold"] == fold}
  group(home, fold)
  primary, direct, one = view(home, fold, "single", *settings["single"])
  meta, combined, together = view(home, fold, "joint", *settings["joint"])
  full = home / (checklist["file"] + ".json")
  check(
    seal(full) == checklist["seal"] and seal(HERE / "native_force.py") == load(full)["program"], "Missing raw agreement"
  )
  full = load(full)
  check(full["source"] == settings["single"][1], "Wrong dense trial")
  totals = defaultdict(Counter)
  reasons = defaultdict(Counter)
  schemas = Counter()
  series = {}
  all_cases = {}
  pairs = Counter()
  for key, row in selected.items():
    provider = row["provider"]
    summary = totals[provider]
    summary["series"] += 1
    ref = joint.lots.name(key)
    joint_row = combined["sources"][ref]
    cross = load(meta / "sources" / (source_batch.key(ref) + ".json"))
    links = cross.get("audit", {})
    summary["companion_tables"] += links.get("comparisons", 0)
    summary["matched_companions"] += links.get("matched", 0)
    cohort = {}
    accepted = {}
    for member in sorted(row["files"]):
      v = direct["sources"][member]
      check(v["raw"] == inventory[member]["seal"], "Capture drift")
      summary["documents"] += 1
      shadow = load(primary / "sources" / (source_batch.key(member) + ".json"))
      measured = shadow.get("audit", {}).get("series")
      entry = cohort[member] = dict(raw=v["raw"], stage=v["status"], blocker=v["blocker"])
      if measured:
        entry.update(schema=measured["schema"], series=measured["raw_pairs"])
        schemas[measured["schema"]] += 1
        summary["parsed"] += 1
      packet = bundle(v, one)
      if not packet:
        reasons[provider][v["blocker"] or v["objects"][0]["blocker"]] += 1
        continue
      summary["tasks"] += 1
      record = full["series"][member]
      check(
        measured["raw_pairs"] == record["series"] and packet["profile"]["digest"] == record["contract"],
        "Unverified task",
      )
      accepted[member] = packet
      entry.update(
        task=packet["name"],
        form=v["objects"][0]["form"],
        optimal=packet["certificate"]["proof"]["value"],
        valid=mask(packet).bit_count(),
        best=packet["choices"]["reference"]["plan"],
      )
    parsed = any("schema" in x for x in cohort.values())
    summary["parsed_groups"] += parsed
    summary["executable"] += bool(accepted)
    summary["several_released"] += len(accepted) >= 2
    fused = bundle(joint_row, together)
    joined = None
    if fused:
      summary["common"] += 1
      proof = fused["certificate"]["proof"]
      check(links["matched"] == links["comparisons"] and len(accepted) >= 2, "Unknown companion alignment")
      shared = joint.lots.common([p["certificate"]["proof"] for p in accepted.values()], proof)
      assignment = fused["choices"]["reference"]
      for p in accepted.values():
        decision, quality = rig.judge(p["profile"], p["certificate"], assignment)
        check(decision["status"] == "pass" and quality["value"] == proof["value"], "Combined optimum fails an original")
      joined = dict(
        valid=shared,
        optimal=proof["value"],
        best=assignment["plan"],
        task=fused["name"],
        form=joint_row["objects"][0]["form"],
      )
    comparisons = []
    for i, j in permutations(accepted, 2):
      p, q = accepted[i], accepted[j]
      if cohort[i]["series"] == cohort[j]["series"]:
        continue
      source = mask(p)
      common = source & mask(q)
      action = p["choices"]["reference"]
      verdict, reward = rig.judge(q["profile"], q["certificate"], action)
      measurement = dict(
        from_file=i,
        to_file=j,
        from_measurement=cohort[i]["schema"],
        to_measurement=cohort[j]["schema"],
        supported=common.bit_count(),
        prior=source.bit_count(),
        rejected=(source & ~common).bit_count(),
        status=verdict["status"],
        optimal=reward["rewards"]["at_bound"],
        failed=[r["rule"] for r in verdict["checks"] if r["status"] == "fail"],
      )
      comparisons.append(measurement)
      pairs.update(
        dict(
          pairs=1,
          supported=measurement["supported"],
          prior=measurement["prior"],
          lost=measurement["rejected"],
          failed_lexicographic_optimum=int(verdict["status"] != "pass"),
          shared_optimum=measurement["optimal"],
        )
      )
    series[key] = dict(
      provider=provider,
      group=row["family"],
      members=cohort,
      common=joined,
      reason=joint_row["blocker"],
      comparisons=comparisons,
    )
    all_cases.update(accepted)
  check(
    set(full["series"]) == set(all_cases)
    and len(series) == combined["files"]
    and sum(len(r["members"]) for r in series.values()) == direct["files"],
    "Wrong denominator",
  )
  return dict(
    format="texsys.force.families/1",
    program=seal(Path(__file__)),
    corpus=checklist,
    settings=settings,
    totals={k: dict(v) for k, v in totals.items()},
    blockers={k: dict(v) for k, v in reasons.items()},
    schemas=dict(schemas),
    comparisons=dict(pairs),
    series=series,
    classes=dict(single=direct["classes"], joint=combined["classes"]),
    interventions=0,
    human_time_s=None,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  a = p.parse_args()
  home = a.home.resolve()
  target = home / "lineage-dev.json"
  check(not target.exists(), "New receipt required")
  dev = dict(single=["dev-a", ONE], joint=["joint-a", MULTI])
  certificate = dict(
    capture="sha256:8a4ddf9b05ad85fcfb0abe297e896279728e11ae52be91d02070df22c8569742",
    file="full-dev",
    seal="sha256:357b98a364185062dd208840f6b342c9fade7f2dc51a1dd678005043a933fef9",
  )
  run = analyze(home, "dev", dev, certificate)
  write(target, run)
  print(run["totals"], run["comparisons"], seal(target))
  for name, (folder, pin) in dev.items():
    print(name, fit(home / folder / "batch/release"))
