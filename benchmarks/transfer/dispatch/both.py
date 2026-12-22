"""Run both pinned specialists on every original group before developing new routing."""

from argparse import ArgumentParser
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pool as inventory  # noqa:E402
from pool import pinned, file_sha, read, dump, focus, ports, check, fingerprint  # noqa:E402

SOURCE = "sha256:16a8c0c1daf9d6cf2112a9b1f26056b3f8a0baea9f4f233ce214688d7adade68"
ROUTES = ("declared", "planes")


def version(w):
  raw = pinned(w / "population.json", SOURCE)
  check(
    raw["code"] == file_sha(Path(inventory.__file__)) and raw["protocol"] == file_sha(HERE / "protocol.md"),
    "Selection changed",
  )
  a = inventory.pinned(w.parent / "focus40/method.json", raw["prior"]["focus40/method.json"])
  b = inventory.pinned(w.parent / "planes43/method.json", raw["prior"]["planes43/method.json"])
  check(
    a["compiler"] == focus.freeze()[0]
    and b["policy"] == ports.policy()
    and raw["engines"] == dict(declared=a["engine"], planes=fingerprint(b["policy"])),
    "Unregistered method",
  )
  return raw, dict(
    population=SOURCE,
    engines=raw["engines"],
    reader=raw["code"],
    script=file_sha(Path(__file__)),
    protocol=raw["protocol"],
  )


def read_keyboard(base, raw, target, engine):
  q = focus.build(raw, target, ["declared"], engine=engine, workers=2)
  h = q["receipt"]
  focus.verify(raw, target, h)
  root = target / "run"
  public = read(root / "index.json")
  plan = read(root / "plan.json")
  stamp = read(root / "scoped/declared/record.json")
  grounds = {v.get("task"): v for v in stamp["entries"].values() if "task" in v}
  rows = {}
  for k, d in public["groups"].items():
    items = plan["groups"][k]
    q = [public["tasks"][t]["task"] for t in d["tasks"]]
    tasks = {t: summary(grounds[t]) for t in q}
    rows[k] = dict(
      routed=bool(items["read"]),
      readings=items["read"],
      roles=items["roles"],
      observed=d["observed"],
      solved=d["solved"],
      status=d["admission"],
      errors=d["errors"],
      issues=d["issues"],
      tasks=tasks,
    )
  return dict(groups=rows, receipt=h, clock=read(target / "timing.json")["elapsed"], release=stamp["release"])


def summary(r):
  return dict(contract=r["contract"], form=r["form"], controls=r["controls"], value=r["metrics"]["value"])


def read_ports(base, raw, target, engine):
  batch = ports.batch
  roots = {raw.name: raw}
  code = batch.material.regular(base / "planes43/upstream.py.txt")
  h = batch.build(roots, [], target, ports, code, engine)
  g, stamp, obs, links, receipt = batch.trusted(target, h, ports.policy(), ports.study, (roots, []))
  rows = {}
  for label, d in links.items():
    k = label.split("/", 1)[1]
    obj = obs[d["source"]]
    t = d["task"]
    tasks = {t: summary(stamp["entries"][d["source"]])} if t else {}
    rows[k] = dict(
      routed=True,
      observed=d["read"] == "pass",
      solved=d["stage"] in {"solved", "verified"},
      status=d["status"],
      errors=[],
      issues=[d["reason"]] if d["reason"] else [],
      tasks=tasks,
      source=d["source"],
    )
    check((obj["status"] == "pass") == rows[k]["observed"], "Port observation mismatch")
  return dict(groups=rows, receipt=h, clock=read(target / "clock.json")["seconds"], release=receipt["release"])


def run(w, route, ref, offset, count):
  source, code = version(w)
  check(code == pinned(w / "control.json", ref), "Different control")
  records = {}
  target = w / "baseline" / route
  target.mkdir(exist_ok=True, parents=True)
  engine = code["engines"][route]
  start = monotonic()
  for name in sorted(source["batches"])[offset::count]:
    raw = w / "raw" / name
    inventory.verify(raw, source, name)
    t = monotonic()
    try:
      data = (read_keyboard if route == "declared" else read_ports)(w.parent, raw, target / name, engine)
    except Exception as problem:
      data = dict(
        error=type(problem).__name__,
        detail=str(problem)[:256],
        groups={k: dict(status="error", issues=[], errors=["shard_failed"], tasks={}) for k in source["batches"][name]},
      )
    check(data["groups"].keys() == set(source["batches"][name]), "Truncated group")
    inventory.verify(raw, source, name)
    records[name] = dump(
      target / (name + ".json"), dict(control=ref, route=route, shard=name, seconds=round(monotonic() - t, 6), **data)
    )
    print(name, data.get("error", "complete") if name.startswith("dev-") else "sealed", flush=True)
  check(version(w)[1] == code, "Previous pipeline changed")
  print(
    dump(
      target / f"shards-{offset}.json",
      dict(control=ref, route=route, seconds=round(monotonic() - start, 6), offset=offset, count=count, shards=records),
    )
  )


def join(w, ref):
  source, code = version(w)
  check(pinned(w / "control.json", ref) == code, "Wrong control")
  merged = {}
  for scope in ROUTES:
    target = w / "baseline" / scope
    group = {}
    seen = {}
    n = read(target / "shards-0.json")["count"]
    for i in range(n):
      p = target / f"shards-{i}.json"
      q = read(p)
      check(
        q["control"] == ref
        and q["route"] == scope
        and (q["count"], q["offset"]) == (n, i)
        and list(q["shards"]) == sorted(source["batches"])[i::n],
        "Missing baseline partition",
      )
      for k, sha in q["shards"].items():
        check(file_sha(target / (k + ".json")) == sha, "Unsealed batch")
      group[str(i)] = dict(receipt=file_sha(p), seconds=q["seconds"])
      seen.update(q["shards"])
    check(seen.keys() == source["batches"].keys(), "Missing specialists")
    merged[scope] = dict(shards=seen, workers=group)
  print(dump(w / "baseline.json", dict(control=ref, inputs=SOURCE, results=merged)))


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("mode", choices=["freeze", "join", *ROUTES])
  a.add_argument("--control")
  a.add_argument("--offset", type=int, default=0)
  a.add_argument("--count", type=int, default=1)
  args = a.parse_args()
  home = args.home.resolve()
  if args.mode == "freeze":
    print(dump(home / "control.json", version(home)[1]))
  elif args.mode == "join":
    join(home, args.control)
  else:
    check(0 <= args.offset < args.count <= 6, "Incorrect partition")
    run(home, args.mode, args.control, args.offset, args.count)
