"""Tabulate paired fixed-choice comparisons without opening private replies."""

from collections import Counter
from statistics import median


def count(bank, name):
  if name is None:
    return "missing"
  row = bank[name]
  if row["status"] == "indeterminate":
    return "indeterminate"
  if row["status"] != "pass":
    return "infeasible"
  return "optimal" if row["rewards"]["at_bound"] else "feasible"


def passed(value):
  return value in {"optimal", "feasible"}


def counts(events):
  c = Counter(events)
  return dict(
    n=sum(c.values()),
    passed=c["feasible"] + c["optimal"],
    optimal=c["optimal"],
    infeasible=c["infeasible"],
    missing=c["missing"],
    indeterminate=c["indeterminate"],
  )


def side(tasks, mode):
  activities = Counter()
  blocked = Counter()
  first = []
  used = []
  efficient = []
  vs = {k: Counter() for k in ("uniform", "constant", "oracle")}
  outcomes = {k: [] for k in vs}
  any_valid = []
  for task in tasks.values():
    bank = task["bank"]
    events = task["episodes"][mode]
    attempts = [e["attempt"] for e in events if e["attempt"] is not None]
    for e in events:
      activities["calls"] += 1
      activities["truncated"] += int(e["finish"] == "length")
      activities["protocol"] += int(e["status"] == "protocol")
      activities["protocol_truncated"] += int(e["finish"] == "length" and e["status"] == "protocol")
      activities["invalid_choice"] += int(e["attempt"] is None and e["status"] != "protocol")
      activities["valid_choice"] += int(e["attempt"] is not None)
    activities["submitted"] += int(any(e["status"] != "protocol" for e in events))
    raw = events[-1]["status"] == "pass"
    activities["raw"] += int(raw)
    activities["raw_optimal"] += int(events[-1].get("optimal", 0))
    activities["repeat"] += int(len(set(attempts)) < len(attempts))
    activities["revision"] += int(len(set(attempts)) >= 2)
    values = [count(bank, n) for n in attempts]
    first.append(values[0] if attempts else "missing")
    best = next((k for k in ("optimal", "feasible", "indeterminate", "infeasible") if k in values), "missing")
    any_valid.append(best)
    activities["recover_first"] += int(not raw and passed(first[-1]))
    activities["recover_any"] += int(not raw and passed(best))
    if attempts:
      idx = attempts[0]
      used.append(idx)
      if passed(first[-1]):
        efficient.append(bank[idx]["rewards"]["efficiency"])
      elif first[-1] == "infeasible":
        blocked[bank[idx]["evidence"]["obstacle"]] += 1
      for k in vs:
        other = task["controls"][k]
        ref = count(bank, other)
        outcomes[k].append(ref)
        c = vs[k]
        c["same"] += int(idx == other)
        if ref in ("missing", "indeterminate") or first[-1] == "indeterminate":
          c["unknown"] += 1
          continue
        c["pairs"] += 1
        c["chosen_only"] += int(passed(first[-1]) and not passed(ref))
        c["control_only"] += int(not passed(first[-1]) and passed(ref))
        if passed(first[-1]) and passed(ref):
          a, b = (bank[n]["conditional"] for n in (idx, other))
          c["both"] += 1
          c["chosen_better"] += int(a < b)
          c["control_better"] += int(a > b)
  return dict(
    events=dict(activities),
    first=counts(first),
    any=counts(any_valid),
    eligible=len(used),
    distinct=len(set(used)),
    most_common=max(Counter(used).values(), default=0),
    paired={k: dict(scores=counts(outcomes[k]), comparison=dict(vs[k])) for k in vs},
    obstacles=dict(blocked),
    median_efficiency=median(efficient) if efficient else None,
  )


def summary(tasks):
  return dict(
    n=len(tasks),
    contracts=len({t["contract"] for t in tasks.values()}),
    observations=len({t["observation"] for t in tasks.values()}),
    solved=sum(len(t["bank"]) for t in tasks.values()),
    results=dict(Counter(a["status"] for t in tasks.values() for a in t["bank"].values())),
    controls={
      k: counts(count(t["bank"], t["controls"][k]) for t in tasks.values()) for k in ("constant", "uniform", "oracle")
    },
    modes={k: side(tasks, k) for k in ("direct", "program")},
  )
