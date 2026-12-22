"""Independent matrix enumeration of the entire dispatch, with counterfactual tests for individual constraints."""

from __future__ import annotations

from functools import lru_cache
from fractions import Fraction as F
from math import ceil, floor
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import traced  # noqa:E402
from traced import check, require, fingerprint, file_sha  # noqa:E402
import plant_limit as kernel  # noqa:E402
import plant_bound as proof  # noqa:E402
import rated_slots  # noqa:E402

SCOPE = dict(project="coldreserve", family="coldreserve", title="Peak cooling reserve", version="33.1.0")
INDEX = HERE.parents[2] / "benchmarks/transfer/evidence/transfer-33/catalogue.json"
CATALOGUE = "sha256:6e34b67e97cbe95c554a81588368e77e87bb64aa8cbb1424b944b0d56f072f61"


def sources():
  return [HERE / "coldreserve.txt", Path(rated_slots.__file__), INDEX]


def prompt(record):
  return sources()[0].read_text().strip()


def recipe(obs):
  check(file_sha(INDEX) == CATALOGUE, "Unregistered machine data")
  options = rated_slots.equipment(json.loads(INDEX.read_bytes()))
  rule = dict(field="aidc", family=SCOPE["family"], observed=obs, study=dict(terms=kernel.TERMS, options=options))
  kernel.validate(rule)
  return rule


def table(q, option, n):
  """Calculate in kg/s, kW and actual temperature rise, with exact rationals."""
  if n == 0:
    return None
  nominal, water, cond, a, b, c, *curves = option
  x, y = F(water, 1000), F(cond, 1000)

  def pumps(flow, kpa):
    return ceil(1000 * flow * kpa / F(980 * 7, 10))

  ep, cp = pumps(x, 160), pumps(y, 120)
  target = F(q * 1000, n) + ep
  light_load = F(q * 1000, n) + floor(x * 160000 * 10 / (1001 * 7))
  if target / (4160 * x) > 11:
    return None
  out = []
  for env, t in enumerate((F(2389, 100), F(2944, 100))):
    lo, hi, p = curves[3 * env : 3 * env + 3]
    if light_load < lo or target > hi:
      return None
    r = target / hi
    motor = ceil(F(n * p, 10**8) * (a + r * (b + c * r)))
    total = (ep + cp) * n + motor
    if motor < 1 or t + F(q * 1000 + total, 4160 * n) / y > 37:
      return None
    out.append(total)
  return out


@lru_cache(maxsize=256)
def cases(q, opts):
  if not q:
    return np.zeros((1, 7), dtype=np.int64)
  a = []
  for i, t in enumerate(opts, 1):
    normal = [table(q, t, n) for n in range(49)]
    for j, p in enumerate(normal):
      if p is None:
        continue
      loss = normal[j - 1] or [-1, -1]
      a.append([i, j, 50000 + t[0] // 5, *p, *loss])
  return np.asarray(a, dtype=np.int64).reshape(-1, 7)


def combos(mat_a, mat_b, cap):
  a, na, ca, qa, ra, da, ea = mat_a.T[:, :, None]
  b, nb, cb, qb, rb, db, eb = mat_b.T[:, None, :]
  base = ca * na + cb * nb
  normal = np.maximum(qa + qb, ra + rb)
  bad = {}
  rows = []

  def note(label, mask, v, m):
    if not mask.any():
      return
    i, j = map(int, np.unravel_index(np.argmin(np.where(mask, v, 2**61)), mask.shape))
    price = int(v[i, j])
    p = [int(a[i, 0]), int(na[i, 0]), int(b[0, j]), int(nb[0, j]), m]
    if label not in bad or price < bad[label][0]:
      bad[label] = price, p

  for mode in range(5):
    protect_left = mode in (1, 3, 4)
    protect_right = mode in (2, 3, 4)
    mode_ok = ((a != 0) | (not protect_left)) & ((b != 0) | (not protect_right))
    if mode == 4:
      mode_ok &= a == b
    install = base + ca * protect_left + cb * (protect_right and mode != 4)
    available = mode_ok.copy()
    peak = normal.copy()
    if not protect_left:
      available &= da >= 0
      peak = np.maximum(peak, np.maximum(da + qb, ea + rb))
    if not protect_right:
      available &= db >= 0
      peak = np.maximum(peak, np.maximum(qa + db, ra + eb))
    v = install + 3 * peak
    valid = available & (peak <= cap)
    note("outage", mode_ok & (normal <= cap) & ~valid, install + 3 * normal, mode)
    note("feeder", available & (peak > cap), v, mode)
    i, j = np.nonzero(valid)
    rows.append(np.c_[a[i, 0], na[i, 0], b[0, j], nb[0, j], np.full_like(i, mode), v[i, j]])
  return np.vstack(rows), bad


@lru_cache(maxsize=128)
def scan(duty, opts):
  import hashlib

  u, v = (cases(q, opts) for q in duty)
  arr, attacks = combos(u, v, sum(duty) * 270)
  order = np.lexsort(arr[:, :5].T[::-1])
  table = arr[order]
  data = np.empty(len(table), dtype=[("plan", "u1", 5), ("cost", "<u8")])
  data["plan"] = table[:, :5]
  data["cost"] = table[:, 5]
  form = "sha256:" + hashlib.sha256(data.tobytes()).hexdigest()
  if not len(arr):
    return dict(count=0, form=form)
  val = int(arr[:, 5].min())
  equal = arr[:, 5] == val
  p = arr[np.flatnonzero(equal)[-1], :5].tolist()
  higher = arr[~equal]
  return dict(
    value=val,
    plan=p,
    count=len(arr),
    form=form,
    ties=int(equal.sum()),
    alternative=higher[higher[:, 5].argmax(), :5].tolist() if len(higher) else None,
    attacks=attacks,
    by_mode=np.bincount(arr[:, 4], minlength=5).tolist(),
    branches=[len(u), len(v)],
  )


def solve(rule):
  duty = tuple(rule["observed"]["design_kw"])
  opts = tuple(map(tuple, rule["study"]["options"]))
  ticket, answer = proof.solve(rule)
  m = scan(duty, opts)
  check(ticket["form"] == m["form"] and ticket["choices"] == m["count"], "Independent dispatch disagreement")
  require(answer is not None, "no_steady_reserve")
  check(ticket["ties"] == m["ties"] and proof.prove(rule, ticket) == m["value"], "Disputed lower bound")
  require(m["alternative"] is not None, "no_quality_alternative")
  controls = traced.controls(answer, dict(plan=m["plan"]), dict(plan=m["alternative"]), [0, 0, 0, 0, 0])
  for key, (_, p) in m["attacks"].items():
    controls[key] = dict(plan=p)
  controls["standby"] = dict(plan=[*m["plan"][:4], 5])
  controls["wrong_spare"] = dict(plan=[1, 1, 2, 1, 4])
  controls["unbounded"] = dict(plan=[1, 49, 1, 49, 0])
  controls["empty_branch"] = dict(plan=[1, 0, 1, 0, 0])
  controls["unknown_part"] = dict(plan=[15, 1, 1, 1, 0])
  return m, ticket, controls


def equivalence(rule, metrics, ticket):
  check(proof.prove(rule, ticket) == metrics["value"], "Unverified optimum")
  return fingerprint([SCOPE["family"], metrics["form"]])
