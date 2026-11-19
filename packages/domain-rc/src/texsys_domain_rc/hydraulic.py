"""Directed supply and return paths in a declared operating configuration."""

from collections import defaultdict, deque


def terminal_network(topology, origins, terminal, junctions):
  upstream = origins | junctions
  downstream = junctions | {terminal}
  return {
    "supply": {key: (a, b) for key, (a, b) in topology["supply"].items() if a in upstream and b in downstream},
    "return": {key: (a, b) for key, (a, b) in topology["return"].items() if a in downstream and b in upstream},
  }


def find_path(links, starts, ends, removed=None):
  adjacent = defaultdict(list)
  for key, (a, b) in links.items():
    if key != removed:
      adjacent[a].append((b, key))
  pending = deque(sorted(starts))
  paths = {name: [] for name in starts}
  while pending:
    name = pending.popleft()
    if name in ends:
      return paths[name]
    for neighbor, key in adjacent[name]:
      if neighbor not in paths:
        paths[neighbor] = [*paths[name], key]
        pending.append(neighbor)
  return None


def round_trip(topology, sources, terminal, removed=None):
  for source in sorted(sources):
    supply = find_path(topology["supply"], {source}, {terminal}, removed)
    returned = find_path(topology["return"], {terminal}, {source}, removed)
    if supply is not None and returned is not None:
      return source, supply, returned
  return None, None, None
