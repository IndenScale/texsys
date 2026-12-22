"""Compose previously verified raw-input builds into cohorts without inferring new answers."""

from __future__ import annotations
from collections import defaultdict, Counter
from pathlib import Path
import re
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "collection"))
import assemble as full  # noqa:E402
from file_policy import check, read, freeze, file_sha, fingerprint, dump, MODELS, cluster, selective, traced  # noqa:E402
import trial_set  # noqa:E402


def policy():
  p = freeze()
  return dict(
    format="texsys.edition/1",
    code=trial_set.programs([Path(__file__), HERE / "edition.py"]),
    engine=fingerprint(p),
    scopes=p["engines"],
    delivery=p["delivery"],
  )


def sealed(path, pin):
  check(path.is_file() and not path.is_symlink() and pin and file_sha(path) == pin, "Missing or altered receipt")
  return read(path)


def identity(paths):
  check(paths, "Missing input partitions")
  tokens = {}
  for name, raw, source, pin in paths:
    check(
      re.fullmatch("[a-zA-Z0-9_-]{1,72}", name) and name not in tokens and re.fullmatch("sha256:[0-9a-f]{64}", pin),
      "Invalid partition identity",
    )
    tokens[name] = pin
  check(len(set(tokens.values())) == len(tokens), "Repeated receipt")
  return tokens


def links(index, scope, stamp):
  """Require both directions of membership, including rejected or incomplete readings."""
  mapped = defaultdict(list)
  known = {}
  for group, entry in index["groups"].items():
    check(entry["product_release"] is False, "Overstated scope")
    for key, stage in entry["scopes"].get(scope, {}).items():
      check(stamp["entries"][key]["stage"] == stage, "Misstated stage")
      mapped[key].append(group)
  check(
    mapped.keys() == stamp["entries"].keys() and index["components"][scope] == stamp["release"],
    "Orphan observation or wrong release",
  )
  for key, row in stamp["entries"].items():
    if "task" in row:
      task = scope + "/" + row["task"]
      t = index["tasks"][task]
      check(
        row["admission"] == "pass"
        and task not in known
        and t["scope"] == scope
        and t["contract"] == row["contract"]
        and t["form"] == row["form"]
        and sorted(mapped[key]) == t["groups"]
        and all(task in index["groups"][g]["tasks"] for g in mapped[key]),
        "Disconnected issued problem",
      )
      known[task] = key
    else:
      check(row["admission"] in ("fail", "indeterminate"), "Missing problem or evaluation error")
  check(known.keys() == {k for k, r in index["tasks"].items() if r["scope"] == scope}, "Lost or added problem")
  return {k: sorted(v) for k, v in mapped.items()}


def incorporate(parts, ledger, pool, rows, groups, shard, scope):
  check(rows.keys() == groups.keys() == pool.keys(), "Missing lineage")
  for k, row in rows.items():
    blob = pool[k]
    entry = ledger.setdefault(k, dict(content=traced.lib.digest(blob), entry=row, sources={}))
    check(
      entry["content"] == traced.lib.digest(blob)
      and entry["entry"] == row
      and parts.setdefault(k, blob) == blob
      and shard not in entry["sources"]
      and groups[k],
      "Conflicting material in " + scope,
    )
    entry["sources"][shard] = groups[k]


def collect(paths, p, out):
  index = identity(paths)
  current = freeze()
  check(fingerprint(current) == p["engine"], "Wrong compiler")
  shards = {}
  items = {s: {} for s in MODELS}
  meta = {s: {} for s in MODELS}
  for shard, raw, source, pin in sorted(paths):
    full.factory.separate(raw, out)
    full.factory.separate(source, out)
    root, record, visible = full.trusted(source, pin, current, raw)
    check(
      visible["components"].keys() == MODELS.keys()
      and all(t["scope"] in {"base", *MODELS} for t in visible["tasks"].values()),
      "Unknown problem family",
    )
    shards[shard] = dict(
      receipt=index[shard],
      content=record["content"],
      groups={k: r["admission"] for k, r in visible["groups"].items()},
      legacy=sum(v["scope"] == "base" for v in visible["tasks"].values()),
      tasks=len(visible["tasks"]),
    )
    for scope in MODELS:
      d = root / "scoped" / scope
      stamp = read(d / "record.json")
      labels = links(visible, scope, stamp)
      g, ref = full.reopen(d, scope, current)
      check(ref == stamp["release"] and p["scopes"][scope] == stamp["engine"], "Unverified input")
      incorporate(items[scope], meta[scope], g.items, stamp["entries"], labels, shard, scope)
    check(full.trusted(source, pin, current)[1] == record, "Input tree changed during collection")
  return shards, items, meta


def totals(shards, scopes):
  n = sum(len(d["groups"]) for d in shards.values())
  mapped = set()
  issued = set()
  clean = set()
  reused = physical = tasks = classes = 0
  unique = set()
  for name, r in scopes.items():
    stamp = r["stamp"]
    c = stamp["summary"]
    physical += c["materials"]
    tasks += c["records"]
    classes += c["classes"]
    forms = set()
    check(stamp["entries"].keys() == r["sources"].keys() and len(stamp["entries"]) == c["materials"], "Lost attachment")
    for k, s in stamp["entries"].items():
      members = {(a, g) for a, groups in r["sources"][k].items() for g in groups}
      check(members and all(g in shards[a]["groups"] for a, g in members), "Unbound group")
      mapped.update(members)
      if "task" in s:
        issued.update(members)
        clean.update((a, g) for a, g in members if shards[a]["groups"][g] == "pass")
        reused += len(r["sources"][k])
        forms.add(s["form"])
        unique.add((stamp["engine"], s["form"]))
    check(len(forms) == c["classes"], "Unexplained decision count")
  legacy = sum(d["legacy"] for d in shards.values())
  check(legacy + reused == sum(d["tasks"] for d in shards.values()), "Partition coverage drift")
  return dict(
    groups=n,
    observed=len(mapped),
    issued=len(issued),
    clean=len(clean),
    legacy=legacy,
    scoped_occurrences=reused,
    materials=physical,
    tasks=tasks,
    classes=classes,
    distinct=len(unique),
    states=dict(Counter(x for s in shards.values() for x in s["groups"].values())),
  )


def publish(scope, parts, meta, out, p):
  g = cluster.Group(MODELS[scope], parts, out / scope, p["scopes"][scope])
  if parts:
    selective.build(g.driver, g.src, g.result, g.engine, p["delivery"])
  stamp = g.assemble(False)
  check(stamp["entries"] == {k: d["entry"] for k, d in meta.items()}, "Design or decision changed in composition")
  g.restored(stamp)
  record = dict(stamp=stamp, sources={k: d["sources"] for k, d in meta.items()})
  dump(out / scope / "record.json", record)
  return record


def compose(paths, out, method):
  t = monotonic()
  p = policy()
  check(fingerprint(p) == method, "Unexpected edition method")
  check(not out.exists(), "Output already exists")
  shards, items, content = collect(paths, p, out)
  reading = monotonic() - t
  out.mkdir(parents=True)
  groups = {}
  phases = {}
  for s in MODELS:
    start = monotonic()
    groups[s] = publish(s, items[s], content[s], out, p)
    phases[s] = round(monotonic() - start, 6)
    print(s, groups[s]["stamp"]["summary"]["classes"], phases[s], flush=True)
  summary = totals(shards, groups)
  check(policy() == p, "Changed tools")
  pins = {s: file_sha(out / s / "record.json") for s in MODELS}
  body = dict(format=p["format"], method=method, shards=shards, scopes=pins, summary=summary, product_release=False)
  receipt = dump(out / "edition.json", body)
  dump(
    out / "timing.json",
    dict(
      receipt=receipt,
      seconds=round(monotonic() - t, 6),
      collection=round(reading, 6),
      compilation=phases,
      human_seconds=None,
    ),
  )
  return receipt


def reopen(out, pin, scope):
  p = policy()
  body = sealed(out / "edition.json", pin)
  check(
    body["method"] == fingerprint(p)
    and body["product_release"] is False
    and body["scopes"].keys() == MODELS.keys()
    and scope in MODELS,
    "Incompatible release",
  )
  path = out / scope
  record = sealed(path / "record.json", body["scopes"][scope])
  stamp = record["stamp"]
  items = {}
  for key in stamp["entries"]:
    src = path / "materials" / fingerprint(key)[7:39]
    check(src.is_file() and not src.is_symlink(), "Missing material")
    items[key] = src.read_bytes()
  check(not items or (path / "batch/receipt.json").is_file(), "Missing group")
  g = cluster.Group(MODELS[scope], items, path, p["scopes"][scope])
  g.restored(stamp)
  return g, record


def verify(paths, out, pin):
  p = policy()
  body = sealed(out / "edition.json", pin)
  check(
    body["method"] == fingerprint(p) and identity(paths) == {k: v["receipt"] for k, v in body["shards"].items()},
    "Different source list",
  )
  shards, items, ledger = collect(paths, p, out)
  check(shards == body["shards"], "Source accounting changed")
  restored = {}
  for scope in MODELS:
    g, r = reopen(out, pin, scope)
    restored[scope] = r
    check(
      items[scope] == g.items
      and r["sources"] == {k: v["sources"] for k, v in ledger[scope].items()}
      and r["stamp"]["entries"] == {k: v["entry"] for k, v in ledger[scope].items()},
      "Unbound material or changed result",
    )
  check(totals(shards, restored) == body["summary"] and policy() == p, "Changed totals")
  return body["summary"]
