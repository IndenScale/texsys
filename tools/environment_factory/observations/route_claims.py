"""Turn an eligible witnessed fact into prospective duties. A product identifier never selects a task."""

from __future__ import annotations
from collections import defaultdict
from fractions import Fraction as F
from pathlib import Path
from math import ceil
import sys
import tomllib

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import dualfeed_study as electrical  # noqa:E402
import primary_study as cooling  # noqa:E402
import traced  # noqa:E402
from traced import fingerprint, check, file_sha  # noqa:E402

ROUTES = tomllib.loads((HERE / "routing.toml").read_text())
STUDIES = dict(dualfeed=electrical, central=cooling)


def path_pin():
  return fingerprint({p.name: file_sha(p) for p in (Path(__file__), HERE / "routing.toml")})


def reduce(v):
  return [v.numerator, v.denominator]


def observations(f):
  a = f["values"]
  if f["kind"] == "facility":
    value = F(*a["printed_w"][1])
    half = F(*a["half_step_w"][1])
    check(a["study_kw"] == ceil((value + half) / 1000), "Different heat duties")
  else:
    value = F(*a["max_w"])
    half = F(*a["upper_w"]) - value
  check(value > half > 0 and F(*a["upper_w"]) == value + half, "Invalid power interval")
  check(half * 2 in {F(10) ** n for n in range(-4, 7)}, "Not a printed precision")
  return dict(kind=f["kind"], rated_w=reduce(value), half_step_w=reduce(half), stress_w=ceil(value + half))


def bind(scope, obs):
  if scope == "dualfeed":
    return obs.copy()
  check(scope == "central" and obs["kind"] == "facility", "Unsupported scope")
  upper = F(*obs["rated_w"]) + F(*obs["half_step_w"])
  return dict(
    basis="it_as_heat",
    total_upper_w=reduce(upper),
    max_sum_w=reduce(upper),
    shares_pct=[0, 100],
    branch_upper_w=[[0, 1], reduce(upper)],
    design_kw=[0, ceil(upper / 1000)],
  )


def scope_id(claim):
  v = claim["values"]
  if claim["kind"] == "equipment":
    return ("equipment", v["model"])
  return ("facility", claim["page"], v["scope"])


def select(kind, record):
  by = defaultdict(list)
  for i, claim in enumerate(record.get("candidates", [])):
    if claim["status"] != "pass" or kind not in ROUTES[claim["kind"]]["groups"]:
      continue
    weights_unconfirmed = claim["values"].get("weight_status") == "unreadable_weight"
    anchors = claim["positions"][:4] if weights_unconfirmed else claim["positions"]
    check(
      record["source"]
      and record["status"] == "pass"
      and len(anchors) >= (1 if claim["kind"] == "facility" else 4)
      and not claim["reason"]
      and not claim["unread"]
      and len(claim["originals"]) >= 2
      and all(
        entry["optical"]["match"] is True
        and entry["primary"]["text"] == entry["secondary"]["text"] == entry["optical"]["text"]
        for entry in anchors
      ),
      "Missing or mismatched optical witness",
    )
    by[scope_id(claim)].append((i, observations(claim)))
  accepted = {}
  refused = []
  for scope, entries in by.items():
    if len({fingerprint(x) for _, x in entries}) > 1:
      refused.append(dict(scope=list(scope), reason="conflicting_duty", candidates=[i for i, _ in entries]))
      continue
    obs = entries[0][1]
    # Repeated identical statements for one facility scope across pages do not create additional obligations.
    key = (*scope[:1], *scope[2:], fingerprint(obs)) if scope[0] == "facility" else scope
    target = accepted.setdefault(key, dict(scope=list(scope), candidates=[], fact=obs))
    target["candidates"].extend(i for i, _ in entries)
  return [accepted[k] for k in sorted(accepted)], refused


def route(k, meta, row, sensor, method):
  check(row["source"] == meta["source"], "Wrong source media")
  chosen, rejected = select(meta["group"], row)
  out = {name: {} for name in STUDIES}
  by = {}
  if meta["canonical"] != k:
    return out, by, rejected
  for item in chosen:
    fact = item["fact"]
    context = item["scope"]
    witness = dict(
      source=row["source"],
      reader=sensor,
      stage=method,
      scope=context,
      evidence=[row["candidates"][i] for i in item["candidates"]],
    )
    reference = fingerprint(witness)
    label = k + "-" + reference[7:31]
    check(label not in by, "Collision in source locator")
    targets = ROUTES[fact["kind"]]["studies"]
    for name in targets:
      value = bind(name, fact)
      out[name][label] = traced.material(
        STUDIES[name].SCOPE["family"],
        row["source"],
        name + "/" + reference,
        value,
        fingerprint([sensor, method]),
        witness,
      )
    by[label] = dict(**item, trace=reference, routes=targets)
  return out, by, rejected
