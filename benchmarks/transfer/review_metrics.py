"""Compute transparent multi-reward controls and paired effects without imputing unqualified quality."""

from collections import Counter
from fractions import Fraction


def check(condition, message):
  if not condition:
    raise ValueError(message)


def efficiency(record):
  rewards = record["rewards"]
  check(rewards["reward"] == int(record["status"] == "pass"), "Inconsistent hard reward")
  if not rewards["reward"]:
    check(
      rewards["efficiency"] == 0 and not rewards["at_bound"] and record["value"] is None and record["gap"] is None,
      "Quality without qualification",
    )
    return None
  value = record["value"]
  gap = record["gap"]
  check(type(value) is int and type(gap) is int and value > gap >= 0, "Inconsistent price")
  ratio = Fraction(value - gap, value)
  check(rewards["at_bound"] == int(not gap) and rewards["efficiency"] == float(ratio), "Efficiency drift")
  return ratio


def summary(actions, levels=(0, 90, 95, 98, 100)):
  check(actions, "No completed decisions")
  roles = next(iter(actions.values())).keys()
  check(all(t.keys() == roles for t in actions.values()), "Unpaired rows")
  metrics = {}
  for k in roles:
    rows = [item[k] for item in actions.values()]
    valid = [q for q in map(efficiency, rows) if q is not None]
    history = [turn for r in rows for turn in r.get("history", [])]
    first = [row["history"][0] for row in rows if row.get("history")]
    check(not first or len(first) == len(rows), "Missing interface trace")
    stats = dict(
      n=len(rows),
      passed=len(valid),
      optimal=sum(q == 1 for q in valid),
      thresholds={str(p): sum(q * 100 >= p for q in valid) for p in levels},
      conditional_efficiency=float(sum(valid) / len(valid)) if valid else None,
      mean_reward_efficiency=float(sum(valid) / len(rows)),
      decisions=dict(Counter(x["status"] for x in rows)),
      failed_rules=dict(Counter(name for row in rows for name in row["failed"])),
    )
    if history:
      stats.update(
        attempts=dict(Counter(x["status"] for x in history)),
        first_pass=sum(row["status"] == "pass" for row in first),
        seconds=round(sum(x["seconds"] for x in rows), 4),
        prompt_tokens=sum(x["prompt_tokens"] for x in rows),
        completion_tokens=sum(x["completion_tokens"] for x in rows),
        truncated=sum(t.get("finish") == "length" for t in history),
      )
    metrics[k] = stats
  return metrics


def comparison(actions, earlier, later):
  table = Counter()
  for rec in actions.values():
    a = efficiency(rec[earlier])
    b = efficiency(rec[later])
    table["paired"] += 1
    table["gained"] += a is None and b is not None
    table["lost"] += a is not None and b is None
    if a is not None and b is not None:
      table["both"] += 1
      table["quality_up"] += b > a
      table["quality_down"] += b < a
      table["quality_even"] += b == a
    else:
      table["neither"] += a is None and b is None
    table["gained_optimum"] += a != 1 and b == 1
    table["lost_optimum"] += a == 1 and b != 1
  return dict(table)
