"""Select a minimum regression set preserving specified, actually observed differences between policies."""

from itertools import combinations
from strategy_bound import covers_required
from strategy_space import bits, maximal, optimizer, require


def contrasts(results, reference):
  """Each isolated violated rule, loss of optimality and direction of paired difference is an obligation."""
  signals = set()
  valid = {}
  for role, z in sorted(results.items()):
    status = z["status"]
    require(status in ("pass", "fail", "indeterminate", "absent"), "Unknown action outcome")
    require((status == "pass") == (z["value"] is not None), "Objective without eligibility")
    require(not z["rejected"] or status == "fail", "Violations without failure")
    if status == "pass":
      require(type(z["value"]) is int and z["value"] >= reference, "Better than the bound")
      signals.add((role, "optimum" if z["value"] == reference else "suboptimal"))
      valid[role] = z["value"]
    else:
      signals.add((role, status))
      for field in z["rejected"]:
        signals.add((role, "violates", field))
        if len(z["rejected"]) == 1:
          signals.add((role, "only", field))
  for a, b in combinations(sorted(results), 2):
    if (a in valid) != (b in valid):
      signals.add((a if a in valid else b, "admitted_instead_of", b if a in valid else a))
    elif a in valid and valid[a] != valid[b]:
      x, y = (a, b) if valid[a] < valid[b] else (b, a)
      signals.add((x, "cheaper_than", y))
  return signals


def panel(cases):
  if not cases or not all(cases.values()):
    raise ValueError("Unknown cases")
  names = sorted(cases)
  targets = sorted(set.union(*cases.values()))
  coverage = [sum(1 << i for i, k in enumerate(targets) if k in cases[n]) for n in names]
  options = maximal(coverage)
  hits, solved = optimizer(list(options), len(targets), False)
  chosen = [names[list(options.values())[i]] for i in hits]
  obligations = [sum(1 << i for i in range(len(names)) if target in cases[names[i]]) for target in targets]
  ok, states = covers_required(obligations, len(chosen))
  require(solved and ok and set.union(*(cases[k] for k in chosen)) == set(targets), "Incomplete or non-minimum panel")
  return dict(
    selected=sorted(chosen),
    classes=len(cases),
    states=states,
    goals=[
      dict(signal=k, count=choices.bit_count(), covered=[names[j] for j in bits(choices) if names[j] in chosen])
      for k, choices in zip(targets, obligations, strict=True)
    ],
  )
