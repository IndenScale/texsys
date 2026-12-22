"""Class-weighted outcomes. An absent history and a failed interface are different observations."""

from collections import Counter
from fractions import Fraction as F
from statistics import median


def check(ok, msg):
  if not ok:
    raise ValueError(msg)


def mean(x):
  return round(float(sum(x, F(0)) / len(x)), 9) if x else None


def unique(data):
  retain = {}
  duplicates = []
  for rec in data:
    code = rec["class_id"]
    if code in retain:
      prior = retain[code]
      check(
        rec["best"] == prior["best"] and rec["restrictions"]["order"] == prior["restrictions"]["order"],
        "Cross-phase class mismatch",
      )
      duplicates.append(
        dict(
          first=prior["key"],
          later=rec["key"],
          class_id=code,
          changes={
            m: [prior["choices"][m]["value"], v["value"]]
            for m, v in rec["choices"].items()
            if prior["choices"][m]["value"] != v["value"]
          },
          historical={
            m: [
              prior["traces"][m]["final"]["status"],
              v["final"]["status"],
              prior["traces"][m]["final"]["value"],
              v["final"]["value"],
            ]
            for m, v in rec["traces"].items()
            if m in prior["traces"]
          },
        )
      )
    else:
      retain[code] = rec
  return list(retain.values()), duplicates


def observations(row):
  out = dict(reference=row["reference"], **row["choices"])
  if "fixed_tightened" in row["restrictions"]:
    out["tightened"] = row["restrictions"]["fixed_tightened"]
  for mode, track in row["traces"].items():
    out[mode] = track["final"]
    out[mode + "_first"] = track["history"][0]["score"]
  return out


def sample_score(x):
  if x is None:
    return "no_proposal"
  if x.get("timeout"):
    return "timeout"
  if x["choice"] is None:
    return "no_proposal"
  return x["status"]


def rate(best, z):
  if sample_score(z) != "pass":
    return None
  check(0 < best <= z["value"] and z["optimal"] == int(best == z["value"]), "Invalid performance")
  return F(best, z["value"])


def paired(rows, a, b):
  diffs = []
  delta = []
  delta_best = []
  for row, x in rows:
    if a not in x or b not in x:
      continue
    u = rate(row["best"], x[a])
    v = rate(row["best"], x[b])
    delta.append(int(v is not None) - int(u is not None))
    delta_best.append(int(v == 1) - int(u == 1))
    if v is not None and u is not None:
      diffs.append(v - u)
  return dict(
    n=len(delta),
    pass_gain=delta.count(1),
    pass_loss=delta.count(-1),
    opt_gain=delta_best.count(1),
    opt_loss=delta_best.count(-1),
    both_pass=len(diffs),
    mean_efficiency_delta=mean(diffs),
    higher=sum(k > 0 for k in diffs),
    tied=diffs.count(0),
    lower=sum(k < 0 for k in diffs),
  )


def scoreboard(group):
  rows = [(r, observations(r)) for r in group]
  methods = {}
  keys = sorted({k for _, v in rows for k in v})
  for k in keys:
    active = [(r, x[k]) for r, x in rows if k in x]
    items = [v for r, c in active if (v := rate(r["best"], c)) is not None]
    states = Counter(sample_score(c) for _, c in active)
    check(sum(states.values()) == len(active) and states["pass"] == len(items), "Missing statuses")
    methods[k] = dict(
      n=len(active),
      unmeasured=len(group) - len(active),
      status=states,
      passed=len(items),
      optimal=items.count(1),
      efficiency=mean(items),
      excess=mean([1 / v - 1 for v in items]),
      median_excess=round(float(median([1 / v - 1 for v in items])), 9) if items else None,
    )
  comparisons = {}
  for a, b in (
    ("blind", "simple"),
    ("blind", "informed"),
    ("blind", "tightened"),
    ("simple", "informed"),
    ("informed", "descent"),
    ("simple", "program"),
    ("informed", "program"),
    ("simple", "direct"),
    ("direct", "program"),
  ):
    if a in keys and b in keys:
      comparisons[a + "_to_" + b] = paired(rows, a, b)
  interface = {}
  for mode in ("direct", "program"):
    runs = [r["traces"][mode] for r in group if mode in r["traces"]]
    turns = [t for run in runs for t in run["history"]]
    interface[mode] = dict(
      n=len(runs),
      unmeasured=len(group) - len(runs),
      turns=len(turns),
      states=Counter(t["status"] for t in turns),
      first=Counter(h["history"][0]["status"] for h in runs),
      no_submission=sum(h["last"] is None for h in runs),
      incomplete=sum(h["last"] is not None and h["final"]["status"] == "indeterminate" for h in runs),
      protocol_episodes=sum(any(t["status"] == "protocol" for t in h["history"]) for h in runs),
      truncations=sum(t["finish"] == "length" for t in turns),
    )
  return dict(classes=len(group), outcomes=methods, pairs=comparisons, interfaces=interface)


def ranks(group, key="order"):
  return {tuple(t["restrictions"][key]) for t in group}


def freedom(group, family):
  facts = [t["restrictions"] for t in group]

  def counts(names):
    return {k: sum(bool(e[k]) for e in facts) for k in names}

  if family == "clearcut":
    result = counts(("requires_rotation", "requires_both_axes", "requires_clearance_search"))
    result.update(
      orientation_orders=len(ranks(group, "orientation_order")),
      changes={
        label: sum(bool(e["action_effect"][label]) for e in facts)
        for label in ("q", "dx", "dy", "width", "height", "width_quality", "height_quality")
      },
    )
  else:
    result = counts(
      ("requires_asymmetry", "requires_mixed_ratings", "requires_nonminimum_cooling", "link_changes_minimum")
    )
    result.update(
      pump_pairs=Counter(str(e["optimal_pump_pairs"]) for e in facts),
      cooling_optima=Counter(str(e["optimal_coolers"]) for e in facts),
      changes={
        label: sum(bool(e["effects"].get(label)) for e in facts) for label in ("pump_pair", "plant", "plant_quality")
      },
    )
    for subject in ("model", "count"):
      for name in ("quality", "hard"):
        result["changes"][subject + "_" + name] = sum(bool(e["effects"][subject][name]) for e in facts)
  return result


def review(family, sets):
  names = list(sets)
  known = [z for p in names if p in ("archived", "dev") for z in sets[p]]
  dev, dev_rep = unique(known)
  base = {v["class_id"] for v in dev}
  held, repeats = unique(sets["first"] + sets["second"])
  unseen = [z for z in held if z["class_id"] not in base]
  all_rows = dev + unseen
  new_structure = [t for t in unseen if tuple(t["restrictions"]["order"]) not in ranks(dev)]
  prior = set()
  prior_struct = set()
  progression = {}
  for p, records in sets.items():
    ids = {t["class_id"] for t in records}
    check(len(ids) == len(records), "Twice selected in a phase")
    order = ranks(records)
    progression[p] = dict(all=len(ids), new=len(ids - prior), orders=len(order), new_orders=len(order - prior_struct))
    prior.update(ids)
    prior_struct.update(order)
  forms = {"known": dev, "held": held, "unseen": unseen, "new_order": new_structure}
  if family == "clearcut":
    for label, name in [
      ("off_axis", "requires_both_axes"),
      ("turn", "requires_rotation"),
      ("beyond_simple", "requires_clearance_search"),
    ]:
      forms[label] = [t for t in unseen if t["restrictions"][name]]
    forms["simple_sufficient"] = [t for t in unseen if not t["restrictions"]["requires_clearance_search"]]
    forms["dev_trajectories"] = [t for t in sets["dev"] if t["traces"]]
  else:
    forms["asymmetric"] = [t for t in dev if t["restrictions"]["requires_asymmetry"]]
    forms["changed_plant"] = [t for t in dev if t["restrictions"]["requires_nonminimum_cooling"]]
    forms["link_sensitive"] = [t for t in dev if t["restrictions"]["effects"]["pump_pair"]]
  for k, values in sets.items():
    if k in ("first", "second"):
      forms[k] = values
  tables = {}
  for name, group in forms.items():
    orders = ranks(group)
    summary = scoreboard(group)
    tables[name] = dict(
      **summary,
      freedom=freedom(group, family),
      orders=len(orders),
      orders_outside_prior=len(orders - ranks(dev)),
      orientation_orders_outside_prior=len(ranks(group, "orientation_order") - ranks(dev, "orientation_order"))
      if family == "clearcut"
      else None,
      keys=[t["key"] for t in group],
    )
  return dict(
    classes=len(all_rows),
    progression=progression,
    duplicates=dict(known=dev_rep, held=repeats),
    orders=sorted(
      [
        dict(
          order=vec,
          prior=sum(tuple(z["restrictions"]["order"]) == vec for z in dev),
          held=sum(tuple(z["restrictions"]["order"]) == vec for z in held),
          unseen=sum(tuple(z["restrictions"]["order"]) == vec for z in unseen),
        )
        for vec in ranks(all_rows)
      ],
      key=lambda d: str(d["order"]),
    ),
    tables=tables,
  )
