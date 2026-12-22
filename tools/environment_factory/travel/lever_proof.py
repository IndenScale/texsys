"""Independently reconstruct feasible sets and minimum prices using integer cross multiplication."""

from itertools import product
from functools import lru_cache
from texsys.evidence import canonical_json_digest as fingerprint


def domain(study):
  arms = study["arms_mm"]
  yield from product(arms, arms, range(len(study["heads"])), range(len(study["stages"])), range(len(study["readout"])))


def cost(s, point):
  a, b, i, j, k = point
  return s["lever_fee"] * (a + b) + s["heads"][i][-1] + s["stages"][j][-1] + s["readout"][k][-1]


def violations(f, s, p):
  a, b, i, j, k = p
  span, K, U, _ = s["heads"][i]
  stroke, effort, reservoir, loss, _ = s["stages"][j]
  pitch, _ = s["readout"][k]
  g, d = s["mn_factor"]
  pressure = f["peak_mgf"] * b * s["load_percent"]
  scale = a * a * K
  return (
    a + b > s["max_span_mm"],
    b * 1000 < f["travel_um"] * s["min_arm_per_stroke"],
    pressure > 100 * a * span,
    pressure * g > 100 * a * d * effort,
    U * a > s["force_error_mgf"] * b,
    b * (pitch * K + 2 * U) > 2 * s["position_error_um"] * K * a,
    any(x * scale + F * b * b > stroke * K * a * b for x, F in f["stroke"]),
    any((w * scale + q * b * b) * g > 2000 * reservoir * d * scale for w, q in f["energy"]),
    f["loss_2"] * g > 2000 * d * loss,
    any(dist * scale - drop * b * b < (K * pitch + 2 * U) * a * b for dist, drop in f["separation"]),
  )


def calculate(r, candidate):
  if type(candidate) is not dict or candidate.keys() != {"plan"}:
    return None
  p = candidate["plan"]
  if type(p) is not list or len(p) != 5 or not all(type(x) is int for x in p):
    return None
  s = r["study"]
  if not set(p[:2]) <= set(s["arms_mm"]) or any(
    i < 0 or i >= len(s[k]) for i, k in zip(p[2:], ("heads", "stages", "readout"), strict=True)
  ):
    return None
  return None if any(violations(r["observed"], s, p)) else cost(s, p)


@lru_cache(maxsize=24)
def encoded(settings):
  import json

  r = json.loads(settings)
  s, f = r["study"], r["observed"]
  admitted = []
  masks = []
  single = {}
  for idx, p in enumerate(domain(s)):
    results = violations(f, s, p)
    if idx % 64 == 0:
      masks.append(0)
    fee = cost(s, p)
    misses = sum(results)
    if not misses:
      masks[-1] |= 1 << (idx % 64)
      admitted.append((fee, *p))
    elif misses == 1:
      i = results.index(True)
      single[i] = min(single.get(i, (fee, *p)), (fee, *p))
  return tuple(sorted(admitted)), tuple(format(m, "016x") for m in masks), tuple(sorted(single.items()))


def feasible(r):
  import json

  return encoded(json.dumps(r, sort_keys=True, separators=(",", ":")))


def solve(r):
  admitted, masks, _ = feasible(r)
  if not admitted:
    return None, None
  fee = admitted[0][0]
  return dict(value=fee, optimal=sum(v[0] == fee for v in admitted), feasible=len(admitted), masks=list(masks)), dict(
    plan=list(admitted[0][1:])
  )


def prove(r, proof):
  actual, certificate = solve(r)
  if not actual or fingerprint(proof) != fingerprint(actual) or calculate(r, certificate) != actual["value"]:
    raise ValueError("Unverified design space")
  return actual["value"]
