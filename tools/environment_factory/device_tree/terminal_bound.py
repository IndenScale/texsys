"""Verify a clique lower bound and a complete coloring certificate independently with bit sets."""

from texsys.evidence import canonical_json_digest as digest


def calculate(rule, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  assignment = candidate["plan"]
  f = rule["observed"]
  if type(assignment) is not list or len(assignment) != len(f["sites"]):
    return None
  masks = [0] * (f["rows"] + f["columns"])
  for frame, (r, c) in zip(assignment, f["sites"], strict=True):
    if type(frame) is not int or not 0 <= frame < rule["study"]["frame_limit"]:
      return None
    b = 1 << frame
    c += f["rows"]
    if (masks[r] | masks[c]) & b:
      return None
    masks[r] |= b
    masks[c] |= b
  return len(set(assignment))


def prove(rule, ticket):
  bound = ticket["value"]
  sites = rule["observed"]["sites"]
  if ticket["contract"] != digest(rule) or type(bound) is not int or not 2 <= bound < len(sites):
    raise ValueError("Invalid certificate")
  axis, terminal = ticket["terminal"]
  if type(axis) is not int or axis not in (0, 1) or type(terminal) is not int:
    raise ValueError("Invalid terminal")
  if sum(site[axis] == terminal for site in sites) != bound or calculate(rule, ticket["achieved"]) != bound:
    raise ValueError("Mismatched clique and attained coloring")
  return bound
