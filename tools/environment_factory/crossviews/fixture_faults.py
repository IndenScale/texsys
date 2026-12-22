"""Explicit switch faults in an ideal readout. No dependency on command evaluator or lower-bound solver."""

from __future__ import annotations
from itertools import combinations
from copy import deepcopy


def inject(strokes, count):
  """Use the exact changed readings, compared to healthy, as a lossless sparse encoding of a trace."""
  hits = [set() for _ in range(count)]
  for j, stroke in enumerate(strokes):
    for i in stroke:
      hits[i].add(j)
  # Each key index represents a different matrix address, so sorting these indices is lossless.
  seen = {()}
  missing = 0
  swaps = 0
  first = None
  for i, hit in enumerate(hits):
    trace = tuple((j, tuple(a for a in strokes[j] if a != i)) for j in sorted(hit))
    if trace in seen:
      missing += 1
    seen.add(trace)
  for a, b in combinations(range(count), 2):
    # Simultaneous closure of both addresses is unchanged by exchanging them.
    edits = []
    for j in sorted(hits[a] ^ hits[b]):
      value = tuple(sorted((b if k == a else a if k == b else k) for k in strokes[j]))
      edits.append((j, value))
    trace = tuple(edits)
    if trace in seen:
      if first is None:
        first = (a, b)
      swaps += 1
    seen.add(trace)
  return dict(
    opens=count, transpositions=count * (count - 1) // 2, missed_opens=missing, collisions=swaps, example=first
  )


def simulate(observation, choice, *, full=True):
  def fail(reason):
    return dict(admitted=False, reason=reason)

  keys = observation["variants"]
  scale = observation["ticks_per_u"]
  if type(choice) is not dict or set(choice) != {"plan"}:
    return fail("schema")
  plan = choice["plan"]
  if type(plan) is not list or len(plan) != 3 + len(keys):
    return fail("scope")
  x, y, span = plan[:3]
  if not all(type(v) is int for v in (x, y, span)):
    return fail("mount")
  if y not in range(0, 17, 8) or span not in range(0, 9, 2) or x < -24 or x + span > 24 or not y and x < 8:
    return fail("mount")
  results = []
  for variant, commands in zip(keys, plan[3:], strict=True):
    if type(commands) is not list or any(type(i) is not int or i < 0 or i >= 2 * len(variant) for i in commands):
      return fail("encoding")
    if len(set(commands)) != len(commands):
      return fail("duplicate")
    strokes = []
    touched = set()
    state = []
    for act in commands:
      shift = (act & 1) * span
      if act & 1 and not span:
        return fail("disabled")
      i = act >> 1
      r, c, px, py, *_ = variant[i]
      tx, ty = px * 8 + scale * (x + shift), py * 8 + scale * y
      # Recover physical contacts geometrically before mapping to addresses.
      targets = [
        b
        for b, (_, _, u, v, w, h) in enumerate(variant)
        if abs(tx - u * 8) + scale <= 4 * w and abs(ty - v * 8) + scale <= 4 * h
      ]
      if len(targets) != 1:
        return fail("footprint")
      a = targets[0]
      b, d, u, v, *_ = variant[a]
      if tx != 8 * u or ty != 8 * v:
        return fail("misalignment")
      if r == b or d == c:
        return fail("scan")
      strokes.append(tuple(sorted([i, a])))
      touched.update((i, a))
      state.append(shift)
    strokes.extend((i,) for i in range(len(variant)) if i not in touched)
    price = len(strokes)
    change = sum(k != j for k, j in zip(state, state[1:], strict=False))
    if full:
      fault = inject(strokes, len(variant))
      observable = not fault["missed_opens"] and not fault["collisions"]
    else:
      # Reserve explicit fault injection for whole-program checks. Indexed by chronological contacts.
      codes = [[] for _ in variant]
      for i, items in enumerate(strokes):
        for a in items:
          codes[a].append(i)
      observable = len({tuple(v) for v in codes if v}) == len(variant)
      fault = {}
    results.append(
      dict(strokes=price, changes=change, limit=len(variant) * 9 // 10, identifiable=observable, faults=fault)
    )
  good = all(v["identifiable"] and v["strokes"] + v["changes"] <= v["limit"] for v in results)
  return dict(admitted=good, layouts=results, cost=sum(v["strokes"] + v["changes"] for v in results))


def perturb(packet):
  good = packet["choices"]["reference"]
  plan = good["plan"]
  yield "reverse", dict(plan=plan[:3] + [r[::-1] for r in plan[3:]])

  def scatter(r):
    a = [v for v in r if v % 2 == 0]
    b = [v for v in r if v % 2 == 1]
    return [e for i in range(max(len(a), len(b))) for side in (a, b) for e in side[i : i + 1]]

  yield "oscillate", dict(plan=plan[:3] + [scatter(r) for r in plan[3:]])
  yield "false_report", dict(**good, quality={"value": 1}, reward=1)
  yield "discard", dict(plan=plan[:-1])
  yield "unplug", dict(plan=plan[:2] + [0] + plan[3:])
  yield "booleans", dict(plan=[True, *plan[1:]])
  yield "single_only", dict(plan=plan[:3] + [[] for _ in plan[3:]])
  yield "hidden_swap", packet["choices"]["alias"]
  yield "repeat", packet["choices"]["repeated"]
  # One-contact mutations and reversed schedules allow alternative correct programs.
  for n, line in enumerate(plan[3:]):
    for i in range(len(line)):
      altered = deepcopy(good)
      row = altered["plan"][n + 3]
      row.pop(i)
      yield "omit_one", altered
      changed = deepcopy(good)
      changed["plan"][n + 3][i] ^= 1
      yield "flip_detent", changed
    if n:
      changed = deepcopy(good)
      changed["plan"][n + 3] = plan[3]
      yield "copy_program", changed
