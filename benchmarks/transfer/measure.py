"""Post-run measurement only. The compiler, judge and model have no dependency on these audit annotations."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import statistics
import sys

import igraph as ig

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools/environment_factory"))
from intake import digest, encode, file_sha, write  # noqa: E402


def load(path):
  return json.loads(path.read_bytes())


def require(ok, detail):
  if not ok:
    raise ValueError(detail)


def timing(rows):
  if not rows:
    return None
  values = sorted(rows)
  return dict(
    n=len(rows),
    median=round(statistics.median(values), 3),
    p95=round(values[math.ceil(len(values) * 0.95) - 1], 3),
    max=round(values[-1], 3),
    sum=round(sum(rows), 3),
  )


def quantitative(recipe):
  f = recipe["observed"]
  if recipe["family"] == "fabric":
    return [f["nodes"], f["packages_per_node"]]
  if recipe["family"] == "thermal":
    return [f["it_kw"], f["liquid_pct"], f["air_pct"]]
  if recipe["family"] == "transfer":
    return [f["it_kw"], f["active"], f["ups_kw"], [[x["count"], x["kw"]] for x in f["distribution"]]]
  return []


class ProblemClasses:
  """Exact equivalence within these recipes. Switch names, contact order and rail labels have no scoring weight."""

  def __init__(self):
    self.problems = {}

  def add(self, key, recipe):
    kind = recipe["family"]
    f = recipe["observed"]
    policy = encode(recipe["study"])
    if kind == "diagnose":
      study = recipe["study"]
      pairs = study["probes"]
      vertices = len(study["endpoints"])
      if len({tuple(sorted(p)) for p in pairs}) == len(pairs):
        g = ig.Graph(n=vertices, edges=pairs)
        shape = tuple(sorted(tuple(sorted(e)) for e in g.permute_vertices(g.canonical_permutation()).get_edgelist()))
        return self.problems.setdefault((kind, "simple", shape), key)
      # Subdivide parallel edges into instrument vertices to preserve multiplicity under relabeling.
      node_color = [0] * vertices + [1] * len(pairs)
      g = ig.Graph(n=len(node_color), edges=[(v, vertices + i) for i, p in enumerate(pairs) for v in p])
      normal = g.permute_vertices(g.canonical_permutation(color=node_color))
      shape = tuple(sorted(tuple(sorted(e)) for e in normal.get_edgelist()))
      return self.problems.setdefault((kind, "multiple", vertices, shape), key)
    if kind == "fixture":
      g = ig.Graph.TupleList([((0, a), (1, b)) for a, b in f["sites"]])
      normal = g.permute_vertices(g.canonical_permutation())
      shape = tuple(sorted(tuple(sorted(edge)) for edge in normal.get_edgelist()))
      return self.problems.setdefault((kind, policy, shape), key)
    values = quantitative(recipe)
    if kind == "transfer":
      values[3] = sorted(kw for n, kw in values[3] for _ in range(n))
    require(values, "Unclassified recipe " + str(kind))
    return self.problems.setdefault((kind, policy, encode(values)), key)


def reason(row, annotation):
  if row["stage"] == "verified":
    return "already_compiled"
  if row["stage"] == "unavailable":
    return "retrieval_failed"
  if row["stage"] == "error":
    return "implementation_error"
  if row["stage"] == "conditional":
    return "needs_confirmation"
  if annotation:
    return {
      "closed": "reusable_extraction",
      "conflict": "ambiguous_source",
      "bounded": "interval_schedule",
      "approximate": "inexact_source",
      "multistate": "state_model",
      "outside": "study_capacity",
      "pair": "no_independent_check",
      "ratio": "no_independent_check",
      "scope": "outside_subject",
      "missing": "missing_source",
      "planned": "outside_subject",
      "dynamic": "missing_rendered_content",
      "redirect": "missing_rendered_content",
      "unavailable": "retrieval_failed",
    }.get(annotation["level"], "unresolved")
  issues = set(row["blockers"])
  if issues & {"no trade-off between distinct test frames", "matrix cardinality"}:
    return "recipe_not_applicable"
  if issues & {
    "zmk_multiple_transforms",
    "zmk_missing_explicit_transform",
    "via_non_switch_legend",
    "via_option",
    "via_kle_row",
    "zmk_transform_expression",
    "via_legend_shape",
  }:
    return "reusable_extraction"
  return "unresolved"


def measure(root, paths, annotations, classes):
  seen = {}
  receipts = {}
  qa = Counter()
  pilot = Counter()
  families = defaultdict(Counter)
  for folder in paths:
    data = load(root / folder / "report.json")
    manifest = load(root / folder / "material.json")
    fingerprint = digest(
      encode({code: {k: v for k, v in row.items() if not k.endswith("_ms")} for code, row in data["subjects"].items()})
    )
    require(data["semantic_digest"] == fingerprint, "Study receipt drift")
    receipts[folder] = {k: data[k] for k in ("semantic_digest", "frozen", "wall_s", "material_s")}
    for code, row in sorted(data["subjects"].items()):
      item = manifest["subjects"][code]
      if code in seen:
        require(
          seen[code]["seal"] == item["seal"]
          and seen[code]["tasks"] == row["tasks"]
          and seen[code]["stage"] == row["stage"]
          and seen[code]["origin"] == item["origin"],
          code + " repeated with drift",
        )
        continue
      reviewed = annotations.get(code)
      quantities = []
      risks = []
      tasks = {}
      for variant, checksum in row["tasks"].items():
        where = root / folder / code / variant
        rec = load(where / "contract.json")
        recipe = rec["recipe"]
        require(
          rec["digest"] == checksum == digest(encode({k: v for k, v in rec.items() if k != "digest"})),
          code + " contract drift",
        )
        require(
          item["seal"] == rec["source"]["seal"] and item["origin"] == rec["source"]["origin"], code + " origin drift"
        )
        topic = recipe["family"]
        ident = code + "/" + variant
        if reviewed and topic != "diagnose":
          values = quantitative(recipe)
          quantities.append(values)
          if topic != reviewed["family"] or values not in reviewed["objects"]:
            risks.append(variant)
        case = load(where / "qa.json")
        require(len(case) == row["qa"][variant]["samples"], code + " incomplete QA")
        for pair in case.values():
          name = pair[0] + "/" + pair[1]
          if row["stage"] == "verified":
            families[topic][name] += 1
            qa[name] += 1
          else:
            pilot[name] += 1
        if row["stage"] == "verified":
          tasks[variant] = classes.add(ident, recipe)
      if reviewed and (Counter(map(encode, quantities)) - Counter(map(encode, reviewed["objects"]))):
        risks.append("excess_occurrences")
      if reviewed and row["stage"] == "verified" and reviewed["level"] != "closed":
        risks.append("unsupported_admission")
      seen[code] = dict(
        stage=row["stage"],
        origin=item["origin"],
        seal=item["seal"],
        format=row["format"],
        reason=reason(row, reviewed),
        tasks=row["tasks"],
        classes=tasks,
        issues=risks,
        blockers=row["blockers"],
        review=reviewed["level"] if reviewed else None,
        quantities=quantities,
        wall_ms=row["wall_ms"],
        solve_ms=row["solve_ms"],
        extensions=row.get("extensions", {}),
        extension_ms=row.get("extension_ms"),
        qa_ms=row["qa_ms"],
        locate_ms=row.get("locate_ms"),
        read_ms=row["read_ms"],
        bytes=row.get("bytes"),
      )
  if any(k.startswith("H") for k in seen):
    # Earlier versions could only be invoked on retrieved files. Keep the original sampling denominator.
    for item in load(HERE / "facilities" / "retrieval.json")["rows"]:
      code = item["id"]
      if code not in seen and item["status"] in ("unavailable", "wrong_type"):
        seen[code] = dict(
          stage="unavailable",
          origin=item["origin"],
          seal=None,
          format="pdf",
          reason="retrieval_failed",
          tasks={},
          classes={},
          issues=[],
          blockers=[item["http"]],
          review="unavailable",
          quantities=[],
          extensions={},
          wall_ms=None,
          read_ms=None,
          extension_ms=None,
          locate_ms=None,
          qa_ms=None,
          bytes=None,
          solve_ms=None,
        )
  cohorts = {}
  for group in sorted({c[0] for c in seen}):
    cohort = {code: v for code, v in seen.items() if code.startswith(group)}
    subjects = list(cohort.values())
    valid = [o for o in subjects if o["stage"] == "verified"]
    problems = [k for r in valid for k in r["classes"].values()]
    diagnostics = [k for r in valid for t, k in r["classes"].items() if t.startswith("diagnose-")]
    review = {}
    if any(r["review"] for r in subjects):
      ref = [k for k, r in cohort.items() if r["review"] == "closed"]
      review = dict(
        eligible=len(ref),
        misses=[k for k in ref if cohort[k]["stage"] != "verified"],
        eligible_objects=sum(len(annotations[k]["objects"]) for k in ref),
        matched_objects=sum(len(o["quantities"]) for o in valid if not o["issues"]),
        discrepancies={k: r["issues"] for k, r in cohort.items() if r["issues"]},
      )
    cohorts[group] = dict(
      subjects=len(cohort),
      counts=dict(Counter(o["stage"] for o in subjects)),
      reasons=dict(Counter(o["reason"] for o in subjects)),
      review=review,
      tasks=len(problems),
      diagnostic_tasks=len(diagnostics),
      diagnostic_classes=len(set(diagnostics)),
      diagnostic_subjects=sum(any(k.startswith("diagnose-") for k in o["classes"]) for o in valid),
      extensions=dict(Counter(why for o in valid for why in o["extensions"].values())),
      distinct=len(set(problems)),
      verified=len(valid),
      new_classes=sum(1 for p in set(problems) if p[0] == group),
      costs={
        k: timing([o[k] for o in subjects if o[k] is not None and o["stage"] != "unavailable"])
        for k in ("wall_ms", "read_ms", "solve_ms", "qa_ms", "bytes", "locate_ms", "extension_ms")
      },
    )
  classes = {
    code + "/" + family: representative for code, x in seen.items() for family, representative in x["classes"].items()
  }
  return dict(
    receipts=receipts,
    total=len(seen),
    groups=cohorts,
    verified=sum(o["stage"] == "verified" for o in seen.values()),
    tasks=len(classes),
    diagnostic_tasks=sum(x["diagnostic_tasks"] for x in cohorts.values()),
    diagnostic_subjects=sum(x["diagnostic_subjects"] for x in cohorts.values()),
    diagnostic_classes=len({v for k, v in classes.items() if "/diagnose-" in k}),
    distinct=len(set(classes.values())),
    equivalents={k: v for k, v in classes.items() if k != v},
    review_conflicts={k: r["issues"] for k, r in seen.items() if r["issues"]},
    observations=dict(qa),
    conditional_qa=dict(pilot),
    qa_by_family={k: dict(v) for k, v in families.items()},
    stages={k: v["stage"] for k, v in seen.items()},
    reasons={k: v["reason"] for k, v in seen.items()},
  )


def compare(root, series, review=None):
  annotations = {**load(HERE / "reviewed.json")["subjects"], **load(HERE / "reviewed-extra.json")["subjects"]}
  if review:
    annotations.update(load(review)["subjects"])
  runs = {}
  transitions = []
  for name, paths in series.items():
    run = measure(root, paths, annotations, ProblemClasses())
    if runs:
      last = next(reversed(runs))
      old = runs[last]["stages"]
      new = run["stages"]
      transitions.append(
        dict(
          before=last,
          after=name,
          paired=len(new.keys() & old.keys()),
          gains=[k for k in old if k in new and new[k] == "verified" and old[k] != "verified"],
          losses=[k for k in old if k in new and new[k] != "verified" and old[k] == "verified"],
          added=sorted(new.keys() - old.keys()),
        )
      )
    runs[name] = run
  return dict(
    format="texsys.measure/1",
    review=file_sha(HERE / "reviewed.json"),
    extra=file_sha(HERE / "reviewed-extra.json"),
    **({"additional_review": file_sha(review)} if review else {}),
    runs=runs,
    transitions=transitions,
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("output", type=Path)
  p.add_argument("--series", action="append", nargs="+", required=True, metavar="RUN")
  p.add_argument("--review", type=Path)
  a = p.parse_args()
  result = compare(a.root, {name: folders for name, *folders in a.series}, a.review)
  write(a.output, result)
  for name, row in result["runs"].items():
    print(
      name, row["total"], row["verified"], row["tasks"], row["distinct"], row["observations"], row["review_conflicts"]
    )
    print({k: [x["verified"], x["distinct"], len(x["review"].get("misses", []))] for k, x in row["groups"].items()})
