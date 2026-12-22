"""Evaluate every eligible firmware and PCB combination and keep the full rejection history."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
APP = ROOT / "tools/environment_factory/registration"
sys.path[:0] = [str(HERE), str(APP)]
import firmware_pool as firmware  # noqa:E402
from firmware_pool import hardware, check, signed, sign, file_sha, PHASES, encode, digest  # noqa:E402
import witness as vw  # noqa:E402
from paired_input import compress  # noqa:E402

BRIDGE = "sha256:5a51a55e753f5154afdc4bfb33929931b6d92a80ad441694494c1b0129dd062d"
POOL = "sha256:6f25c27007b2bf2a83d19f324526c47cced86a7c2ed1a02a9795a0f5353f97b5"
PREVIOUS = "sha256:5a1f16b2d1627298107a5a068827b85d704c2a7bf419306ef7016aaaa91c97dd"


def program():
  dep = [Path(m.__file__) for m in (vw, firmware, hardware, vw.qmk, vw.circuits, sys.modules["paired_input"])]
  dep += [
    Path(__file__),
    HERE / "test_firmware_pool.py",
    APP / "test_witness.py",
    HERE / "pairing.md",
    HERE / "protocol.md",
    APP.parent / "time_series/uv.lock",
  ]
  return dict(
    format="texsys.key.registration/1",
    membership=POOL,
    prior=PREVIOUS,
    bridge=BRIDGE,
    pitch_um=vw.PITCH,
    limit_um=vw.LIMIT,
    files={str(p.relative_to(ROOT)): file_sha(p) for p in dep},
  )


def recover(w, phase, board_pin):
  method = signed(w / "method.json", BRIDGE)
  check(hardware.method() == method, "Changed bridge")
  table = signed(w / "boards" / (phase + ".json"), board_pin)
  paths, sources = hardware.sources(w, phase)
  check(
    table["pool"] == hardware.POOL
    and table["engine"] == BRIDGE
    and table["phase"] == phase
    and paths == table["links"]
    and sources.keys() == table["records"].keys(),
    "Missing material",
  )
  data = {}
  for k, r in table["records"].items():
    f = w / "boards" / phase / k[7:]
    item, content = hardware.validate(f, k, BRIDGE)
    check(r == item, "Changed signed evidence")
    if r["status"] != "pass":
      data[k] = dict(status=r["status"], reason=r["reason"], source=r["record"])
      continue
    try:
      result = vw.footprint(content, (f / "positions.csv").read_bytes())
      data[k] = dict(status="pass", reason=None, source=r["record"], count=len(result["sites"]), **result)
    except vw.Missing as exc:
      data[k] = dict(status="indeterminate", reason=str(exc), source=r["record"])
  return paths, data


def choose(config, options, omitted, dimensions, docs, boards):
  base = dict(available=len(docs), ignored=omitted, layouts=len(options), comparisons=[], matches=[], stages={})
  candidates = {k: boards[k] for k in sorted(docs) if boards[k]["status"] == "pass"}
  tests = Counter()
  eligible = []
  for keys, names in options.items():
    for k, board in candidates.items():
      result = vw.pair(keys, board)
      base["comparisons"].append(dict(board=k, aliases=names, **result))
      tests[result["stage"]] += 1
      if result["stage"] == "coupled":
        base["matches"].append(dict(source=k, macro=names, count=len(keys), transforms=result["ambiguity"]))
        eligible.append((k, keys, result))
  base["stages"] = dict(boards=len(candidates), **tests)
  absent = None
  if not docs:
    absent = "missing_hardware"
  elif not options:
    absent = "unsupported_layout"
  elif not candidates:
    absent = "no_declared_positions"
  elif not (tests["location"] + tests["geometry"] + tests["coupled"]):
    absent = "different_key_count"
  elif not (tests["geometry"] + tests["coupled"]):
    absent = "different_positions"
  elif not tests["coupled"]:
    absent = "no_network_correspondence"
  elif len(eligible) > 1:
    absent = "multiple_supported_pairs"
  if absent:
    return dict(**base, status="indeterminate", reason=absent)
  check(len(eligible) == 1, "Unresolved pair")
  k, keys, alignment = eligible[0]
  facts = compress([keys], dimensions)
  binding = dict(
    layout=vw.fingerprint(keys),
    source=boards[k]["source"],
    positions=vw.fingerprint(boards[k]["sites"]),
    topology=vw.fingerprint(boards[k]["ends"]),
    firmware=config["source"]["view"],
    transforms=vw.fingerprint(alignment),
  )
  return dict(**base, status="pass", reason=None, selected=k, facts=facts, binding=binding)


def attach(w, config, paths, boards, links):
  data = firmware.view(w, config["source"])
  refs = links[config["guide"]]["documents"]
  docs = {k for r in refs for k in paths.get(r, {}).values()}
  try:
    dims, options, issues = vw.layouts(data.get("metadata", {}))
  except vw.Missing as exc:
    return dict(status="indeterminate", reason=str(exc), available=len(docs), stages={}, comparisons=[], matches=[])
  return choose(config, options, issues, dims, docs, boards)


def count(records, configs):
  measures = dict(total=list(records))
  for name, test in [
    ("declared_board", lambda r: r["available"]),
    ("placed", lambda r: r["stages"].get("boards")),
    ("count_matches", lambda r: any(x["stage"] != "count" for x in r["comparisons"])),
    ("position_matches", lambda r: any(x["stage"] in {"geometry", "coupled"} for x in r["comparisons"])),
    ("circuit_matches", lambda r: r["matches"]),
    ("admitted", lambda r: r["status"] == "pass"),
  ]:
    measures[name] = [k for k, r in records.items() if test(r)]

  def totals(rows):
    return dict(
      configurations=len(rows),
      named_products=len({tuple(configs[k]["name"]) for k in rows if configs[k]["name"]}),
      prior_configuration=sum(bool(configs[k]["prior"]) for k in rows),
    )

  return dict(
    stages={k: totals(v) for k, v in measures.items()},
    statuses=dict(Counter(d.get("reason") or d["status"] for d in records.values())),
    comparison=dict(Counter(r["reason"] or r["stage"] for z in records.values() for r in z["comparisons"])),
  )


def run(w, phase, old, board, policy):
  config = signed(w / "pairing.json", policy)
  check(config == program(), "Unregistered method")
  check(phase != "dev" or old == PREVIOUS, "Different calibration")
  prior = signed(w / "prior" / (phase + ".json"), old)
  links, items = firmware.cohort(w, POOL, phase)
  check(
    prior["phase"] == phase and prior["membership"] == digest(encode(items)) and prior["pool"] == POOL,
    "Changed configuration scope",
  )
  start = monotonic()
  paths, boards = recover(w, phase, board)
  decoded = monotonic()
  results = {}
  times = {}
  for key, item in items.items():
    tic = monotonic()
    results[key] = attach(w, item, paths, boards, links)
    times[key] = round(1000 * (monotonic() - tic), 5)
  stats = count(results, items)
  stats["readings"] = dict(Counter(r["reason"] or r.get("unresolved") or "bound" for r in boards.values()))
  elapsed = monotonic() - start
  check(config == program() and file_sha(w / "boards" / (phase + ".json")) == board, "Reader drift")
  row = dict(
    format="texsys.registered.pairs/1",
    phase=phase,
    plan=policy,
    earlier=old,
    views=board,
    positions=boards,
    records=results,
    summary=stats,
  )
  mark = sign(w / "joined" / (phase + ".json"), row)
  path = w / "joined" / (phase + "-time.json")
  if not path.exists():
    sign(path, dict(receipt=mark, total=round(elapsed, 4), read=round(decoded - start, 4), ms=times))
  print(mark, stats, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["freeze", *PHASES])
  p.add_argument("--prior")
  p.add_argument("--boards")
  p.add_argument("--method")
  args = p.parse_args()
  home = args.home.resolve()
  if args.phase == "freeze":
    print(sign(home / "pairing.json", program()))
  else:
    run(home, args.phase, args.prior, args.boards, args.method)
