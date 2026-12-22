"""Post-run risk audit. Fit blind submissions on development records, then replay without reading held-out features."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
from time import monotonic
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1] / "tools/environment_factory"
sys.path[:0] = [str(WORK / "scoped"), str(HERE / "provenance"), str(HERE / "plant")]
import open_loop as blind  # noqa:E402
from cluster import seal, check, read, file_sha, fingerprint  # noqa:E402

BANKS = {
  "dev": "sha256:9a97fee7e6a50470d7b8dfc24cbe1478cb688b2cdeca44ade9f4701466489a90",
  "first": "sha256:06ed5f2e92b7293946f7d5d37a32bcf84d0465f02e92abb3f783e0c6770556d8",
  "second": "sha256:eb4d179563666f77953d76e47702864d1d4c202becd5e5016b65396a0e6ebf5d",
}
COLD = "sha256:6dac19e77995df92de789b18f4d30fb306906658dea620088e89fbba665e1741"


def panel_options(study, reps):
  # Monotonicity in stock size. Every legal sheet can be enlarged to one of these two extremes.
  m = len(reps)
  width = 227
  bits = np.zeros((m, 2, 4, width, 29), dtype=np.uint8)
  best = defaultdict(int)
  positions = 0
  for pos, unit in enumerate(reps):
    rows = tuple(unit["rule"]["observed"]["rows"])
    hits = tries = 0
    for q, y, h, w1, w2, x0, free in study.proof.allowed(rows):
      tries += free.bit_count()
      expanded = free << (113 + x0)

      def clip(n, mask=expanded, a=w1, b=w2):
        left = 113 + a - n
        right = 113 + n - b
        return 0 if max(a, b) > n else mask & ((1 << (right + 1)) - (1 << left))

      if h <= 420:
        bits[pos, 0, q, 113 + y] = np.frombuffer(expanded.to_bytes(29, "little"), np.uint8)
      bits[pos, 1, q, 113 + y] = np.frombuffer(clip(81).to_bytes(29, "little"), np.uint8)
      value = unit["value"]
      if value % h:
        continue
      w = value // h
      winners = clip(min(113, (w - 12) // 5))
      while winners:
        b = winners & -winners
        x = b.bit_length() - 114
        winners ^= b
        check(max(50, 5 * study.proof.interval(w1, w2, x) + 12) == w, "Improper bounding sheet")
        best[q, x, y, w, h] |= 1 << pos
        hits += 1
    check(tries == unit["placements"] and hits == unit["ties"], "Shift or optimum omitted")
    positions += tries
  masks = {}
  for orientation, (w, h) in enumerate(((580, 420), (420, 580))):
    votes = np.unpackbits(bits[:, orientation], axis=-1, bitorder="little")[..., :width]
    packed = np.packbits(votes, axis=0, bitorder="little").reshape((m + 7) // 8, -1).T.copy()
    for k, row in enumerate(packed):
      v = int.from_bytes(row.tobytes(), "little")
      if v:
        q, t = divmod(k, width * width)
        y, x = divmod(t, width)
        masks[q, x - 113, y - 113, w, h] = v
  return masks, best, dict(shifts=positions, maximal_sheet_actions=len(masks), optimal_actions=len(best))


def cooling_options(study, reps):
  masks = defaultdict(int)
  best = defaultdict(int)
  counts = 0
  for i, case in enumerate(reps):
    total = ties = 0
    for action, cost in study.proof.feasible(*study.proof.inputs(case["rule"])):
      total += 1
      masks[action] |= 1 << i
      if cost == case["value"]:
        best[action] |= 1 << i
        ties += 1
    check(total == case["count"] and ties == case["ties"], "Dispatch coverage mismatch")
    counts += total
  return masks, best, dict(designs=counts, accepted_actions=len(masks), optimal_actions=len(best))


def restore(w, domain, phase):
  if domain == "panel":
    import layout_cost as run

    pin = run.BATCHES[phase]
    study = run.panel.study
    root = w / "sheets"
    run.panel.frozen(root, run.POLICY)
    group, stamp = run.panel.sources(w, phase, root, pin, run.POLICY)
  else:
    import reserve_trials as plant

    pin = BANKS[phase]
    study = plant.study
    root = w / "resilient"
    plant.frozen(root, COLD)
    group, stamp = plant.sources(w, phase, root, pin, COLD)
  release = group.restored(stamp)
  units = []
  for entry in stamp["entries"].values():
    if not entry.get("task"):
      continue
    packet = read(release / "parts" / entry["subject"] / "packet.json")
    check(packet["profile"]["digest"] == entry["contract"], "Unbound contract")
    units.append(
      dict(
        form=entry["form"],
        rule=packet["profile"]["recipe"],
        **{k: v for k, v in entry["metrics"].items() if k != "form"},
      )
    )
  return study, pin, units


def fit(w, domain):
  study, pin, items = restore(w, domain, "dev")
  trials = blind.build(study, items, panel_options if domain == "panel" else cooling_options)
  return dict(
    format="texsys.blind.offline/1",
    domain=domain,
    training=pin,
    program=file_sha(Path(__file__)),
    method=file_sha(Path(blind.__file__)),
    **trials,
  )


def replay(w, domain, control):
  path = w / "blind" / "dev.json"
  check(file_sha(path) == control, "Changed predictor")
  study = read(path)
  check(
    study["domain"] == domain
    and study["program"] == file_sha(Path(__file__))
    and study["method"] == file_sha(Path(blind.__file__)),
    "Changed method",
  )
  previous = set()
  stages = {}
  for phase in ("dev", "first", "second"):
    judge, pin, items = restore(w, domain, phase)
    result = blind.evaluate(judge, items, study, previous)
    if phase == "dev":
      check(study["training"] == pin, "Unseen features in development")
      for key, role in [("pass", "passed"), ("optimal", "optimal")]:
        for r, t in zip(result[key], study["goals"][key]["choices"], strict=True):
          check(r["records"][role] == t["records"] and r["all_classes"][role] == t["classes"], "Dominance mismatch")
    stages[phase] = dict(receipt=pin, results=result)
    previous.update(i["form"] for i in items)
  return dict(
    format="texsys.blind.replay/1", predictor=control, inputs=fingerprint(study), domain=domain, stages=stages
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("domain", choices=("panel", "reserve"))
  p.add_argument("--predictor")
  a = p.parse_args()
  w = a.home.resolve()
  t = monotonic()
  result = replay(w, a.domain, a.predictor) if a.predictor else fit(w, a.domain)
  name = "replay" if a.predictor else "dev"
  print(seal(w / "blind" / (name + ".json"), result), round(monotonic() - t, 5))
