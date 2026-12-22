"""Search inventory additions in nondecreasing nominal VA. No task indexed controls."""

from __future__ import annotations
from itertools import product
from copy import deepcopy
from comparison import calculate
from capacity_proof import verify
from procurement import underlying, incremental, expanded
from optimizer import solve
from criteria import compile_recipe


def price(r, doc):
  if r["family"] != "procure":
    return calculate(r, doc)
  if calculate(expanded(r), doc) is None:
    return None
  paid = 0
  at = sum(t["count"] for t in r["observed"]["ups"])
  for extension in incremental(r):
    stocks = doc["plan"][at : at + extension["count"]]
    paid += extension["va"] * sum(sum(u) > 0 for u in stocks)
    at += extension["count"]
  return paid


def purchases(r, cut, extra=2):
  if verify(r, cut) <= r["study"]["parts"]:
    raise ValueError("No proof of insufficient inventory")
  query = deepcopy(r)
  query["family"] = "procure"
  query["study"]["each_spare_limit"] = extra
  pools = incremental(query)
  if (
    len(pools) > 4
    or len(query["observed"]["ups"]) + len(pools) > 8
    or sum(e["count"] for e in expanded(query)["observed"]["ups"]) > 96
  ):
    return dict(status="indeterminate", reason="supplement_limit")
  baseline = underlying(query)
  prices = [e["va"] for e in pools]
  width = len(r["observed"]["racks"]) * 2
  n = sum(i["count"] for i in r["observed"]["ups"])
  options = sorted(
    (sum(k * v for k, v in zip(ns, prices, strict=True)), ns)
    for ns in product(range(extra + 1), repeat=len(pools))
    if any(ns)
  )
  trace = []
  proposals = []
  for end, (target, order) in enumerate(options):
    if end >= 12:
      break
    study = deepcopy(baseline)
    for units, nominal in zip(order, prices, strict=True):
      if units:
        study["observed"]["ups"].append(dict(count=units, va=nominal))
    program = compile_recipe(study)
    solution = solve(program, loose=True, work=0.3)
    if solution["status"] == "indeterminate" and not proposals:
      solution = solve(program, loose=True, work=2.0)
    trace.append(dict(va=target, counts=order, status=solution["status"]))
    if solution["status"] != "pass":
      continue
    rows = solution["plan"]
    out = rows[:n]
    i = n
    for size in order:
      out.extend(rows[i : i + size])
      out.extend([0] * width for _ in range(extra - size))
      i += size
    paid = price(query, dict(plan=out))
    if paid is None or not min(prices) <= paid <= target:
      raise ValueError("Cost disagreement")
    proposals.append((paid, out))
    if len({a[0] for a in proposals}) >= 2:
      break
  if not proposals:
    return dict(status="indeterminate", reason="no_qualified_stock_expansion", trace=trace)
  proposals.sort()
  best, plan = proposals[0]
  alt = proposals[-1][1]
  if alt == plan:
    alt = [line[width // 2 :] + line[: width // 2] for line in plan]
  other = price(query, dict(plan=alt))
  if other is None or alt == plan:
    raise ValueError("Alternative must remain feasible")
  lower = min(prices)
  return dict(
    status="pass",
    recipe=query,
    trace=trace,
    plan=plan,
    value=best,
    alternative=alt,
    other=other,
    lower=lower,
    exact=best == lower,
  )
