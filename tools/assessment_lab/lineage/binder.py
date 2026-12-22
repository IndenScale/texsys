"""Project the complete paired cohorts, including every missing or indeterminate input. Never grade in a browser."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
import json
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rescore import closure, EVIDENCE, compare, check, file_sha, fingerprint, projection  # noqa:E402

SUMMARY = "sha256:f7261d4f977042e18240228f382c144a0bf1f2f6d91128e85c529f8ffb147581"
PHASES = ("dev", "first", "second")


def read(path, expected):
  check(path.is_file() and not path.is_symlink() and file_sha(path) == expected, "Evidence changed " + str(path))
  return json.loads(path.read_bytes())


def save(path, data):
  raw = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode() + b"\n"
  with path.open("xb") as out:
    out.write(raw)
  return file_sha(path)


def snapshots():
  data = read(EVIDENCE / "reporting/summary.json", SUMMARY)
  check(not data["pending"] and not data["products_released"], "Missing receipts or unintended release")

  def take(v, stem):
    name = f"transfer-{v}/{stem}.json"
    return read(EVIDENCE / name, data["inputs"][name])

  return data, take


def row(v, uid, raw, label, old, observed, reason, locator, **metadata):
  files = [dict(name=r["member"], stamp=r["sha"]) for r in raw["files"].values()]
  return dict(
    version=v,
    uid=uid,
    kind=raw["kind"],
    phase=raw["phase"],
    label=label,
    prior=bool(old),
    observed=observed,
    reason=reason,
    receipt=f"transfer-{v}/{locator}.json",
    files=files,
    metadata=metadata,
    links=[],
  )


def link(entry, scope, packet, contract, shape, folder, work):
  check(re.fullmatch(r"d[0-9a-f]{20}-[a-z0-9]+", packet) and "/" not in scope, "Unrecognized task")
  path = folder / "batch/release/parts" / packet.split("-")[0].upper() / "packet.json"
  detail = (scope, packet, contract, shape, path)
  key = scope + "/" + contract
  # Identical records within a run may be linked by multiple addresses.
  original = work.setdefault(key, detail)
  if original != detail:
    check(
      original[:-1] == detail[:-1]
      and not original[-1].is_symlink()
      and not path.is_symlink()
      and file_sha(original[-1]) == file_sha(path),
      "Conflicting contract link",
    )
  entry["links"].append(dict(id=key, scope=scope, task=packet, form=shape, contract=contract))


def ports(root, take, work):
  raw = take(43, "population")["entries"]
  for p in PHASES:
    locator = "results/" + p
    stamp = take(43, locator + "/stamp")
    for key, r in take(43, locator)["rows"].items():
      origin = raw[key]
      check(origin["phase"] == p and origin["kind"] == r["kind"], "Port cohort reassigned")
      entry = row(
        43,
        key,
        origin,
        " / ".join(origin["identity"]),
        r["existing"],
        r["read"] == "pass",
        r["reason"],
        locator,
        view=r["view"],
        shared=r["shared"],
        source=r["source"],
        rack=r["rack"],
        stage=r["stage"],
      )
      if r["task"]:
        task = stamp["entries"][r["source"]]
        check(task["task"] == r["task"] and task["form"] == r["form"], "Port packet mismatch")
        link(entry, "planes", r["task"], task["contract"], task["form"], root / "release" / p / "data/scope", work)
      yield entry


def mixed(root, take, work):
  raw = take(44, "population")["sources"]
  for p in PHASES:
    for unit in take(44, "results/" + p)["shards"]:
      locator = "results/" + unit
      former = [take(44, "baseline/" + k + "/" + unit)["groups"] for k in ("declared", "planes")]
      for key, r in take(44, locator)["groups"].items():
        origin = raw[key]
        check(origin["phase"] == p and origin["batch"] == unit, "Dispatch cohort reassigned")
        layout, io = r.get("layout", {}), r.get("ports", {}).get("origin", {})
        if layout.get("offset") is not None:
          layout = dict(layout, offset=[str(v) for v in layout["offset"]])
        name = layout.get("model") or io.get("model")
        label = " / ".join(name) if name and all(name) else origin["identity"]
        if origin["kind"] == "ports":
          label = next(iter(origin["files"].values()))["member"].rsplit("/", 1)[0]
        past = [task for old in former for task in old[key]["tasks"]]
        entry = row(
          44,
          key,
          origin,
          label,
          past,
          r["observed"],
          r["reason"],
          locator,
          source=r["source"],
          stage=r["stage"],
          scope=r["scope"],
          previous_tasks=past,
          layout=layout,
          view=io.get("view"),
        )
        if r["task"]:
          link(
            entry,
            r["scope"],
            r["task"],
            r["metrics"]["contract"],
            r["form"],
            root / locator / "data" / r["scope"],
            work,
          )
        yield entry


def addresses(root, take, work):
  raw = take(45, "population")["records"]
  for p in PHASES:
    obj = take(45, p)
    reg = obj["index"]
    for key, r in reg["groups"].items():
      src = raw[key]
      check(src["phase"] == p and r["pdf"] == ([src["sha"]] if src["sha"] else []), "Address changed")
      origin = dict(kind="publication", phase=p, files={})
      old = obj["original"][key]
      obs = obj["scans"].get(src["sha"])
      reason = obs["reason"] if obs else src["status"]
      facts = []
      for h in r["claims"]:
        claim = reg["claims"][h]
        check(claim["source"] == src["sha"], "Unbound operator statement")
        pages = sorted({obs["record"]["observations"][i]["page"] for i in claim["observations"]})
        facts.append(dict(trace=claim["trace"], pages=pages, **claim["values"]))
      entry = row(
        45,
        key,
        origin,
        src["domain"] + " / " + src["url"].rsplit("/", 1)[-1],
        old["issued"],
        r["observed"],
        reason,
        p,
        url=src["url"],
        domain=src["domain"],
        source=src["sha"],
        previous_tasks=old["tasks"],
        facts=facts,
        evidence=sorted(obs["record"]["issues"]) if obs else [],
        status=src["status"],
      )
      if src["sha"]:
        entry["files"] = [dict(name=src["url"], stamp=src["sha"])]
      for n in r["tasks"]:
        b = reg["tasks"][n]
        k = b["scope"]
        link(entry, k, b["task"], b["contract"], b["form"], root / "new" / p / "run/scoped" / k, work)
      entry["links"].sort(key=lambda x: (x["scope"] != "joint", x["scope"]))
      yield entry


def intake(config):
  data, take = snapshots()
  work = {}
  entries = {}
  for root, reader in [(config.ports, ports), (config.dispatch, mixed), (config.power, addresses)]:
    for entry in reader(root, take, work):
      key = entry["uid"]
      check(
        key not in entries
        and bool(entry["links"]) != bool(entry["reason"])
        and data["inputs"][entry["receipt"]]
        and entry["label"],
        "Incomplete or repeated exposure " + key,
      )
      projection.portable(entry)
      entries[key] = entry
  for v, index in [(43, "planes"), (44, "dispatch"), (45, "conditions")]:
    for p in PHASES:
      group = [e for e in entries.values() if e["phase"] == p and e["version"] == v]
      counts = data[index]["phases"][p]
      counts = counts["combined"] if v == 43 else counts["total"] if v == 44 else counts
      check(
        len(group) == counts["groups" if v == 43 else "n"]
        and sum(bool(g["links"]) for g in group) == counts["issued"]
        and sum(g["observed"] for g in group) == counts["observed"]
        and sum(g["prior"] for g in group) == counts[{43: "previous", 44: "prior", 45: "earlier"}[v]]
        and len({(link["scope"], link["form"]) for g in group for link in g["links"]}) == counts["classes"],
        "Stage projections differ " + str(v) + p,
      )
  return entries, work


def reopen(spec):
  scope, name, contract, shape, path = spec
  check(not path.is_symlink() and path.is_file(), "Missing original " + name)
  data = json.loads(path.read_bytes())
  return compare(contract, name, scope, data)


def deliver(config):
  entries, work = intake(config)
  print(len(entries), len(work), Counter(v[0] for v in work.values()), flush=True)
  seal = closure()
  if config.pilot:
    tested = set()
    for key, spec in work.items():
      if spec[0] not in tested:
        reopen(spec)
        tested.add(spec[0])
    print(sorted(tested))
    return
  out = config.output
  out.mkdir(parents=True)
  batches = defaultdict(list)
  for i, k in enumerate(sorted(work)):
    batches[f"part-{i // 96:03}"].append(k)
  parts = {}
  decisions = Counter()
  registry = {}
  total = Counter()
  trace = {}
  with ProcessPoolExecutor(max_workers=config.jobs, mp_context=get_context("spawn")) as workers:
    for label, keys in batches.items():
      packets = dict(zip(keys, workers.map(reopen, [work[k] for k in keys], chunksize=3), strict=True))
      for k, j in packets.items():
        scope = work[k][0]
        check(j["item"]["profile"]["source"]["extractor"] == seal["engines"][scope], "Different task method")
        decisions.update(v["decision"]["status"] for v in j["options"].values())
        registry[k] = projection.freeze(j)
        trace[k] = label
        total[scope] += 1
      parts[label] = save(out / (label + ".json"), packets)
      print(label, len(registry), dict(decisions), flush=True)
  identity = fingerprint(dict(summary=SUMMARY, code=file_sha(Path(__file__)), versions=seal))
  manifest = dict(
    format="texsys.source.review/1",
    summary=SUMMARY,
    identity=identity,
    code=file_sha(Path(__file__)),
    closure=seal,
    parts=parts,
    items=registry,
    origins={k: fingerprint(v) for k, v in entries.items()},
    scopes=dict(total),
    decisions=dict(decisions),
    count=len(entries),
    links=sum(len(v["links"]) for v in entries.values()),
    issued=sum(bool(v["links"]) for v in entries.values()),
  )
  manifest["catalog"] = save(out / "catalog.json", dict(identity=identity, groups=entries, index=trace))
  check(closure() == seal and file_sha(EVIDENCE / "reporting/summary.json") == SUMMARY, "Drift while rendering")
  print(save(out / "manifest.json", manifest), dict(total), flush=True)


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  for arg in ("ports", "dispatch", "power", "output"):
    a.add_argument(arg, type=Path)
  a.add_argument("--jobs", type=int, default=6, choices=range(1, 13))
  a.add_argument("--pilot", action="store_true")
  deliver(a.parse_args())
