from fractions import Fraction
from itertools import combinations
from random import Random

from texsys_domain_rc.makeup_reserve import makeup_endurance


def test_endurance_matches_every_network_cut_and_conserves_the_allocation():
  rng = Random(1214)
  nodes = ["A", "B", "J", "X", "Y"]
  for _ in range(45):
    tanks = {"A": rng.randrange(2, 40), "B": rng.randrange(2, 40)}
    loads = {"X": rng.randrange(1, 5), "Y": rng.randrange(1, 5)}
    links = [(a, b, rng.randrange(7)) for a in nodes[:3] for b in nodes[2:] if a != b]
    bounds = []
    for n in range(len(nodes)+1):
      for subset in combinations(nodes, n):
        unmet = sum(v for k, v in loads.items() if k not in subset)
        crossing = sum(q for a, b, q in links if a in subset and b not in subset)
        if unmet > crossing:
          bounds.append(Fraction(sum(v for k, v in tanks.items() if k not in subset), unmet-crossing))
    answer = makeup_endurance(tanks, loads, links)
    assert answer["hours"] == float(min(bounds))
    balance = dict.fromkeys(nodes, 0.)
    for row in answer["allocation"]:
      volume = row["volume_m3"]
      if "tank" in row:
        assert 0 <= volume <= tanks[row["tank"]]
        balance[row["tank"]] += volume
      elif "plant" in row:
        assert abs(volume - loads[row["plant"]] * answer["hours"]) < 1e-12
        balance[row["plant"]] -= volume
      else:
        balance[row["from"]] -= volume
        balance[row["to"]] += volume
    assert max(map(abs, balance.values())) < 1e-12
