"""Supply quality metrics across measured phases or poles."""


from graphlib import TopologicalSorter


def voltage_deviation_pct(interval_v, nominal_v):
  if nominal_v <= 0:
    raise ValueError("Nominal voltage must be positive.")
  return [(value / nominal_v - 1) * 100 for value in interval_v]


def interval_envelope(intervals):
  values = list(intervals)
  return [min(pair[0] for pair in values), max(pair[1] for pair in values)]


def distribution_paths(parents, sources, memberships, busways):
  """Track UPS groups and any unprotected or undistributed path to energized nodes."""
  groups, no_ups, no_distribution, energized = {}, set(), set(), set()
  for node in TopologicalSorter(parents).static_order():
    upstream = parents[node] & energized
    if node not in sources and not upstream:
      continue
    energized.add(node)
    groups[node] = set().union(*(groups[parent] for parent in upstream))
    if node in memberships:
      groups[node].add(memberships[node])
    elif node in sources or upstream & no_ups:
      no_ups.add(node)
    if node not in busways and (node in sources or upstream & no_distribution):
      no_distribution.add(node)
  return groups, no_ups, no_distribution


def supplying_ups(parents, electrical):
  """Return reachable last UPS identities, retaining None for a direct supply path."""
  states = {}
  for key in TopologicalSorter(parents).static_order():
    inherited = {value for parent in parents[key] for value in states[parent]}
    kind = electrical[key]
    states[key] = {None} if kind == "source" else {key} if kind == "ups" and inherited else inherited
  return states
