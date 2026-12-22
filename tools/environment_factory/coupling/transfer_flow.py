"""Independent loss-by-loss check of a mobile auxiliary transfer block and divisible two-source loads."""

from __future__ import annotations
from fractions import Fraction as F
import networkx as nx


def inspect(load, options, plan, aux, link, *, split=False):
  if not (
    type(load) is int
    and type(aux) is int
    and load > 0
    and aux >= 0
    and type(link) is int
    and 0 <= link < 3
    and type(plan) is list
    and len(plan) == 6
    and all(type(x) is int for x in plan)
  ):
    raise ValueError("Invalid capacity request")
  banks = []
  for i, n in zip(plan[::2], plan[1::2], strict=True):
    if not 1 <= i <= len(options) or not 1 <= n <= 48:
      raise ValueError("Invalid cabinet")
    va, watts, _ = options[i - 1]
    size = 30 * min(F(19, 20) * va, watts)
    if int(size) != size:
      raise ValueError("Non-integral unit")
    banks.append((int(size), n))
  nodes = "ABC"
  paths = [("A", "B"), ("B", "C"), ("C", "A")]
  answers = {}
  for lost in ["normal", *nodes]:
    trials = {}
    for support in ["pool"] if split else paths[link]:
      if support == lost:
        continue
      g = nx.DiGraph()
      total = (load + aux) * 30
      for j, (a, b) in enumerate(paths):
        watts = (12, 10, 8)[j] * load
        g.add_edge("start", j, capacity=watts)
        for k in (a, b):
          if k != lost:
            g.add_edge(j, k, capacity=watts)
      g.add_edge("start", "pump", capacity=aux * 30)
      for zone, (size, n) in zip(nodes, banks, strict=True):
        if zone == lost:
          continue
        if zone == support or (split and zone in paths[link]):
          g.add_edge("pump", zone, capacity=aux * 30 if split else size)
        g.add_edge(zone, "sink", capacity=n * size)
      flow, _ = nx.maximum_flow(g, "start", "sink", flow_func=nx.algorithms.flow.edmonds_karp)
      trials[support] = total - flow
    answers[lost] = trials
  return dict(deficits_w30=answers, pass_all=all(min(d.values()) == 0 for d in answers.values()))
