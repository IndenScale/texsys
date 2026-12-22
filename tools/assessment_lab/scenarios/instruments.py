"""Rebuild engineering views for signed decisions. These measurements never confer points."""

from fractions import Fraction as F
from pathlib import Path
import sys
import networkx as nx
import shapely as sh
from shapely.affinity import translate, rotate

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EVIDENCE = ROOT / "benchmarks/transfer/evidence"
sys.path.insert(0, str(ROOT / "tools/environment_factory/collection"))
from file_policy import check, read, cluster, traced, dump, MODELS, ROOT as CANONICAL, file_sha, fingerprint  # noqa:E402
import transfer_flow  # noqa:E402

check(CANONICAL == ROOT, "Source tree drift")
__all__ = [
  "HERE",
  "ROOT",
  "EVIDENCE",
  "MODELS",
  "check",
  "cluster",
  "traced",
  "read",
  "dump",
  "file_sha",
  "fingerprint",
  "cycle",
  "laminate",
  "electric",
  "evaluate",
  "frame",
  "contact",
]


def contact(keys, mount, commands, scale):
  offset, rise, span = mount
  lookup = {tuple(k[2:4]): i for i, k in enumerate(keys)}
  check(len(lookup) == len(keys), "Unresolved centers")
  hits = [[] for _ in keys]
  program = []
  last = None
  changes = 0
  for code in commands:
    i, b = divmod(code, 2)
    _, _, u, v, *_ = keys[i]
    x = F(8 * u + (offset + b * span) * scale, 8)
    y = F(8 * v + rise * scale, 8)
    check((x, y) in lookup, "Missing physical counterpoint")
    j = lookup[x, y]
    check(keys[i][0] != keys[j][0] and keys[i][1] != keys[j][1], "Conflicting contact pair")
    if last is not None and b != last:
      program.append(["change", b])
      changes += 1
    last = b
    hits[i].append(len(program))
    hits[j].append(len(program))
    program.append(["pair", i, j, b])
  for j, trace in enumerate(hits):
    if not trace:
      trace.append(len(program))
      program.append(["single", j])
  blind = [[a, b] for a in range(len(hits)) for b in range(a + 1, len(hits)) if hits[a] == hits[b]]
  return dict(program=program, change=changes, strokes=len(program) - changes, missed=blind)


def cycle(rule, move):
  facts = rule["observed"]
  result = MODELS["declared"].faults.simulate(facts, move)
  check(result.get("layouts"), "Cannot depict an out-of-scope trajectory")
  for i, (v, r) in enumerate(zip(facts["variants"], result["layouts"], strict=True)):
    p = contact(v, move["plan"][:3], move["plan"][3 + i], facts["ticks_per_u"])
    check(
      r["strokes"] == p["strokes"]
      and r["changes"] == p["change"]
      and r["faults"]["missed_opens"] == 0
      and r["faults"]["collisions"] == len(p["missed"])
      and r["identifiable"] == (not p["missed"])
      and r["faults"]["transpositions"] == len(v) * (len(v) - 1) // 2,
      "Unreconciled fault trace",
    )
    r.update(program=p["program"], missed=p["missed"])
  check(result["cost"] == sum(len(r["program"]) for r in result["layouts"]), "Cycle count drift")
  return result


def frame(settings, facts):
  q, x, y, a, b = settings
  w, h = [v * 5000 for v in facts["frame"]]
  u, v = facts["inset_um"]
  ww, hh, uu, vv = (h, w, v, u) if q % 2 else (w, h, u, v)

  def place(size, inset, rotated, second, d, stock):
    # Centers in half-micrometers. This also represents negative stock margins without rounding them away.
    lo = min(inset, d * 5000 + second)
    hi = max(size - inset, d * 5000 + rotated - second)
    offset = 1000 * stock - lo - hi
    return size + offset, rotated + offset + d * 10000, 1000 * stock + lo - hi

  p1, p2, gx = place(w, u, ww, uu, x, a)
  h1, h2, gy = place(h, v, hh, vv, y, b)
  return dict(first=[p1, h1], second=[p2, h2], combined_um=[gx, gy])


def laminate(rule, move, faces=None):
  p = move["plan"]
  placement = frame(p, rule["observed"])
  if faces is not None:
    q, _, _, a, b = p
    centers = placement["first"], placement["second"]
    fixed, moving = (
      [translate(rotate(g, 90 * rotation, origin=(0, 0)), c[0] / 2000, c[1] / 2000) for g in faces]
      for c, rotation in zip(centers, [0, q], strict=True)
    )
    bounds = sh.total_bounds([*fixed, *moving])
    edge = min(bounds[0], bounds[1], a - bounds[2], b - bounds[3])
    gap = min(f.distance(m) for f in fixed for m in moving)
    check(
      abs(gap - sh.distance(sh.GeometryCollection(fixed), sh.GeometryCollection(moving))) < 1e-6,
      "Geometry distance drift",
    )
    placement.update(gap_nm=round(gap * 1e6), edge_nm=round(float(edge) * 1e6))
  return placement


def transfer(zones, upper, demand, power, lost, pair):
  candidates = []
  for support in [pair, (pair + 1) % 3]:
    if lost == support:
      continue
    supplied = min(power, upper[support])
    used = [0, 0, 0]
    used[support] = supplied
    # Fixed integer vertices and edge order. Push/relabel can return different optimal branch
    # flows when a bucket contains several equal-height vertices with salted string identities.
    network = nx.DiGraph()
    network.add_nodes_from(range(8))
    for i, need in enumerate(demand):
      network.add_edge(6, i, capacity=need)
      for j in (i, (i + 1) % 3):
        if j != lost:
          network.add_edge(i, 3 + j, capacity=need)
    for j, z in enumerate(zones):
      if j != lost:
        network.add_edge(3 + j, 7, capacity=z - used[j])
    total, arcs = nx.maximum_flow(network, 6, 7, flow_func=nx.algorithms.flow.dinitz)
    firm = [[arcs[i].get(3 + j, 0) for j in range(3)] for i in range(3)]
    unmet = [need - sum(row) for need, row in zip(demand, firm, strict=True)]
    for j in range(3):
      used[j] += sum(row[j] for row in firm)
      check(
        all(row[j] >= 0 and (not row[j] or j in {i, (i + 1) % 3}) for i, row in enumerate(firm))
        and 0 <= used[j] <= (0 if j == lost else zones[j]),
        "Transfer breaks network boundaries",
      )
    check(sum(used) == total + supplied and min(unmet) >= 0, "Transfer failed to conserve power")
    candidates.append(
      dict(zone=support, draw=supplied, loads=firm, used=used, missing=unmet, deficit=sum(unmet) + power - supplied)
    )
  return min(candidates, key=lambda c: (c["deficit"], c["zone"]))


def electric(rule, move):
  p = move["plan"]
  options = rule["study"]["options"]
  f = rule["observed"]
  pump = f["coolers"][p[0] - 1][3]
  plants = []
  zones = []
  upper = []
  for m, n in zip(p[2::2], p[3::2], strict=True):
    va, w, g = options[m - 1]
    size = min(w, F(19 * va, 20)) * 30
    check(int(size) == size and 1 <= n <= 48, "UPS range")
    upper.append(int(size))
    zones.append(int(size) * n)
    plants.append(dict(va=va, w=w, grams=g, number=n))
  demand = [s * f["stress_w"] for s in (12, 10, 8)]
  alt = transfer_flow.inspect(f["stress_w"], options, p[2:], pump, p[1] - 1)
  states = []
  for i, label in enumerate(["normal", "A", "B", "C"]):
    tile = transfer(zones, upper, demand, 30 * pump, i - 1, p[1] - 1)
    check(tile["deficit"] == min(alt["deficits_w30"][label].values()), "Different load allocation and flow")
    states.append(tile)
  return dict(
    states=states, capacity=zones, upper=upper, groups=demand, components=plants, pump_w=pump, admitted=alt["pass_all"]
  )


def evaluate(scope, profile, certificate, move, *, visual=True, faces=None):
  model = MODELS[scope]
  rule = profile["recipe"]
  client = traced.lib.qualified
  check(rule["family"] == model.SCOPE["family"] and certificate["contract"] == profile["digest"], "Unbound design")
  hard = client.judge(profile, model.kernel, None if move is None else traced.lib.encode(move))
  quality = client.earned(profile, hard, certificate, model.proof)
  actual = model.proof.calculate(rule, move)
  check(
    hard["product_release"] is False
    and (hard["quality"]["value"] if hard["quality"] else None) == actual
    and hard["reward"] == int(actual is not None),
    "Unconfirmed decision",
  )
  result = dict(design=move, decision=hard, merit=quality)
  if visual:
    if scope == "clearance":
      view = laminate(rule, move, faces)
      projected = {row["rule"]: row["value"] for row in hard["checks"]}
      check(view["combined_um"] == [projected["combined_edge_" + a] for a in "xy"], "Margin readback mismatch")
      if faces and hard["reward"]:
        check(view["edge_nm"] >= 7050000 and view["gap_nm"] >= 2100000, "Admitted vector outside clearance")
    else:
      view = electric(rule, move) if scope == "joint" else cycle(rule, move)
      check(hard["reward"] == int(view["admitted"]), "Projection contradicts decision")
    result["view"] = view
  return result
