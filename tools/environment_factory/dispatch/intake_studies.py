"""根据资料内容与层级签发声明级治具或端口预留任务。"""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parent))
import triage  # noqa:E402
from triage import check, ports, batch, STUDIES, fingerprint  # noqa:E402
from catalogue import read, file_sha, seal, seconds, lib, selective  # noqa:E402


def policy():
  return triage.policy([Path(__file__)])


def family(root, rows, data, method, scope):
  spec = method["scopes"][scope]
  obs = {k: r["result"] for k, r in data.items() if r["scope"] == scope}
  members = {k: r for k, r in rows.items() if r["source"] in obs}
  g = batch.cluster.Group(STUDIES[scope], batch.selected(spec, obs), root / scope, spec["engine"])
  return g, obs, members


def join(rows, data, adjudicators):
  check({r["source"] for r in rows.values()} == data.keys(), "Unregistered source")
  links = {}
  for scope, (_, observed, members, stamp) in adjudicators.items():
    for k, row in batch.attach(members, observed, stamp).items():
      check(k not in links, "Duplicate scope")
      links[k] = dict(scope=scope, **row)
  for k, row in rows.items():
    src = row["source"]
    d = data[src]
    if d["scope"] is None:
      item = d["result"]
      check(item == triage.unresolved(item["reason"]) and k not in links, "Ambiguity cannot issue")
      links[k] = dict(
        source=src,
        scope=None,
        read="indeterminate",
        stage="routing",
        status="indeterminate",
        reason=item["reason"],
        task=None,
        form=None,
      )
    check(k in links and links[k]["scope"] == d["scope"], "Omitted decision")
    check(not row["missing"] or links[k]["reason"] == "missing_member", "Missing original")
  check(rows.keys() == links.keys(), "Wrong population")
  return links


def statement(root, method, rows, data, adjudicators, links):
  stamps = {n: v[-1] for n, v in adjudicators.items()}
  return dict(
    format=triage.FORMAT,
    method=fingerprint(method),
    identity=fingerprint([method, rows, data, stamps, links]),
    summary={k: d["summary"] for k, d in stamps.items()},
    releases={k: d["release"] for k, d in stamps.items()},
    groups=len(rows),
    sources=len(data),
    states=dict(Counter(r["status"] for r in links.values())),
    product_release=False,
    tree=fingerprint(batch.harbor_pack.inventory(root)),
    clock=file_sha(root.parent / "clock.json"),
  )


def trusted(out, receipt, method, inputs=None):
  path = out / "receipt.json"
  root = out / "data"
  check(
    not out.is_symlink()
    and out.is_dir()
    and {p.name for p in out.iterdir()} == {"data", "receipt.json", "clock.json"}
    and not root.is_symlink()
    and all(not p.is_symlink() and p.is_file() and p.stat().st_nlink == 1 for p in (path, out / "clock.json"))
    and receipt
    and file_sha(path) == receipt,
    "Unrecognized collection",
  )
  record = read(path)
  check(
    record["method"] == fingerprint(method)
    and record["tree"] == fingerprint(batch.harbor_pack.inventory(root))
    and record["clock"] == file_sha(out / "clock.json"),
    "Untrusted method or artifacts",
  )
  rows = read(root / "sources.json")
  if inputs:
    check(triage.snapshot(*inputs)[0] == rows, "Changed inputs or relationships")
  data = read(root / "observations.json")
  adjudicators = {}
  for n in STUDIES:
    g, obs, members = family(root, rows, data, method, n)
    stamp = read(root / (n + ".json"))
    g.restored(stamp)
    adjudicators[n] = (g, obs, members, stamp)
  links = join(rows, data, adjudicators)
  check(
    links == read(root / "links.json")
    and statement(root, method, rows, data, adjudicators, links) == record
    and file_sha(path) == receipt,
    "Broken lineage",
  )
  return adjudicators, data, links, record


def build(inputs, out, archive, code, engine, previous=None):
  start = monotonic()
  method = policy()
  check(fingerprint(method) == engine and not out.exists() and not out.is_symlink(), "Unexpected method or output")
  for root in inputs[0].values():
    lib.batches.separate(root, out)
  prior = {}
  old = {}
  if previous:
    lib.batches.separate(previous[0], out)
    prior, old, _, _ = trusted(*previous, method)
  rows, groups = triage.snapshot(*inputs)
  active = {k: v for k, v in groups.items() if k not in old or old[k]["result"]["status"] == "error"}
  prepared = seconds(start)
  t = monotonic()
  fresh = triage.observe(active, archive, code)
  data = {k: fresh[k] if k in active else old[k] for k in groups}
  reading = seconds(t)
  out.parent.mkdir(parents=True, exist_ok=True)
  with TemporaryDirectory(dir=out.parent) as temp:
    work = Path(temp) / "build"
    root = work / "data"
    root.mkdir(parents=True)
    seal(root / "sources.json", rows)
    seal(root / "observations.json", data)
    t = monotonic()
    adjudicators = {}
    perf = {}
    for n in STUDIES:
      g, obs, members = family(root, rows, data, method, n)
      reuse = None
      if prior and prior[n][-1]["release"]:
        reuse = (prior[n][0].result, prior[n][-1]["release"])
      if g.items:
        perf[n] = selective.build(g.driver, g.src, g.result, g.engine, method["delivery"], reuse)
      stamp = g.assemble(False)
      seal(root / (n + ".json"), stamp)
      adjudicators[n] = (g, obs, members, stamp)
    links = join(rows, data, adjudicators)
    seal(root / "links.json", links)
    solving = seconds(t)
    check(policy() == method and triage.snapshot(*inputs)[0] == rows, "Changes during issue")
    if previous:
      trusted(*previous, method)
    seal(
      work / "clock.json",
      dict(
        prepared=prepared,
        reading=reading,
        solving=solving,
        seconds=seconds(start),
        read=len(active),
        reused=len(data) - len(active),
        build=perf,
        human_seconds=None,
        prior=previous[1] if previous else None,
      ),
    )
    receipt = seal(work / "receipt.json", statement(root, method, rows, data, adjudicators, links))
    trusted(work, receipt, method)
    check(not out.exists() and not out.is_symlink(), "Output exists")
    work.rename(out)
  return receipt


def presses(observation, candidate, hard):
  facts = observation["facts"]
  replay = STUDIES["declared"].faults.simulate(facts, candidate)
  check(replay["admitted"] and replay["cost"] == hard["quality"]["value"], "Unrealized test program")
  x, y, step, *schedules = candidate["plan"]
  scale = facts["ticks_per_u"]
  programs = []
  for keys, sequence, verification in zip(facts["variants"], schedules, replay["layouts"], strict=True):
    xy = {(row[2], row[3]): i for i, row in enumerate(keys)}
    strokes = []
    seen = set()
    for cmd in sequence:
      i, k = divmod(cmd, 2)
      u, v = keys[i][2:4]
      j = xy[u + (x + k * step) * scale // 8, v + y * scale // 8]
      seen.update([i, j])
      strokes.append(dict(mode=k, addresses=[keys[i][:2], keys[j][:2]], centers=[keys[i][2:4], keys[j][2:4]]))
    for i, row in enumerate(keys):
      if i not in seen:
        strokes.append(dict(mode=None, addresses=[row[:2]], centers=[row[2:4]]))
    check(len(strokes) == verification["strokes"], "Missing strokes")
    programs.append(dict(layout=keys, commands=strokes, verification=verification))
  return dict(
    observation=fingerprint(observation),
    decision=hard["digest"],
    extent=observation["extent"],
    matrix=facts["matrix"],
    ticks_per_u=scale,
    mount_eighths=[x, y, step],
    cycles=replay["cost"],
    programs=programs,
    product_release=False,
  )


def score(inputs, out, receipt, key, design):
  methods = policy()
  judges, data, links, _ = trusted(out, receipt, methods, inputs)
  v = links[key]
  check(v["task"] and v["status"] == "pass", "No executable problem")
  g, _, _, stamp = judges[v["scope"]]
  report = lib.batches.score(g.driver, g.src, g.result, stamp["release"], v["task"], design)
  hard = report["decision"]
  check(
    hard["contract"] == stamp["entries"][v["source"]]["contract"] and hard["product_release"] is False, "Wrong scope"
  )
  result = dict(
    receipt=receipt, group=key, source=v["source"], scope=v["scope"], task=v["task"], product_release=False, **report
  )
  if hard["status"] == "pass":
    candidate = batch.traced.loads(lib.qualified.candidate(design).decode())
    check(fingerprint(candidate) == hard["candidate"], "Design changed")
    f = ports.deliver if v["scope"] == "planes" else presses
    result["deliverable"] = f(data[v["source"]]["result"], candidate, hard)
  trusted(out, receipt, policy(), inputs)
  return result


def pack(inputs, out, receipt, destination, prefix="mixed"):
  for path in [out, *inputs[0].values()]:
    lib.batches.separate(path, destination)
  judges, _, _, _ = trusted(out, receipt, policy(), inputs)
  destination.mkdir(parents=True, exist_ok=True)
  result = {}
  for scope, (g, _, _, stamp) in judges.items():
    if stamp["summary"]["records"]:
      result[scope] = batch.trial_set.archive(g.restored(stamp), g, stamp, prefix + "-" + scope, destination)
  check(result, "Empty collection")
  trusted(out, receipt, policy(), inputs)
  return result


def cli(argv=None):
  parser = ArgumentParser(description=__doc__)
  sub = parser.add_subparsers(dest="action", required=True)
  sub.add_parser("freeze")
  for action in ("build", "verify", "score", "pack"):
    p = sub.add_parser(action)
    p.add_argument("out", type=Path)
    p.add_argument("--raw", type=Path, action="append", required=True)
    p.add_argument("--missing", type=Path, help="缺件组名的 JSON 数组")
    p.add_argument("--relations", type=Path, help="组名到上层至末端文件名数组的 JSON 字典")
    if action == "build":
      p.add_argument("--reader", type=Path, required=True)
      p.add_argument("--framework", type=Path, required=True)
      p.add_argument("--engine", required=True)
      p.add_argument("--reuse", type=Path)
      p.add_argument("--prior")
    else:
      p.add_argument("--expect", required=True)
    if action == "pack":
      p.add_argument("dest", type=Path)
    if action == "score":
      p.add_argument("group")
      p.add_argument("candidate", type=Path)
  a = parser.parse_args(argv)
  if a.action == "freeze":
    print(fingerprint(policy()))
    return 0
  roots = {p.absolute().name: p.absolute() for p in a.raw}
  check(len(roots) == len(a.raw), "Repeated shard")
  inputs = (roots, read(a.missing) if a.missing else [], read(a.relations) if a.relations else {})
  if a.action == "build":
    check(bool(a.reuse) == bool(a.prior), "Both path and digest required for reuse")
    print(
      build(
        inputs, a.out, a.framework, batch.material.regular(a.reader), a.engine, (a.reuse, a.prior) if a.reuse else None
      )
    )
    return 0
  if a.action == "score":
    result = score(inputs, a.out, a.expect, a.group, a.candidate)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True))
    return lib.batches.status_exit_code(result["status"])
  if a.action == "pack":
    pack(inputs, a.out, a.expect, a.dest)
  print(json.dumps(trusted(a.out, a.expect, policy(), inputs)[-1], sort_keys=True))
  return 0


if __name__ == "__main__":
  raise SystemExit(cli())
