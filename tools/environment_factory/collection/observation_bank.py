"""Build once for shared media. Each consumer independently verifies the relevant reader, bytes and evidence."""

import sys
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw_readers as bridge  # noqa:E402
from file_policy import ROUTES, classify, check, fingerprint, file_sha, read, factory, dump, freeze  # noqa:E402

FORMAT = "texsys.reader.bank/1"


def method(policy):
  check(set(ROUTES["dispatch"]) == bridge.READERS.keys(), "Different observation methods")
  return fingerprint([FORMAT, file_sha(Path(__file__)), bridge.stamp(policy)])


def destination(folder, role, key):
  return folder / role / (key[7:] + ".json")


def plan(root):
  manifest, many, groups = classify.plan(root)
  files = {}
  joins = {}
  pair = ROUTES["pair"]
  limits = ROUTES["limits"]
  for label, g in groups.items():
    selected = {}
    hold = {}
    requests = {}
    for name, kind in g.roles.items():
      parent = label + "/" + name if many else name
      if parent in manifest["held"]:
        hold[name] = manifest["held"][parent]["reason"]
        continue
      requests[name] = list(ROUTES["read"].get(kind, []))
    boards = [n for n, t in g.roles.items() if t == pair["primary"]]
    companions = [n for n, t in g.roles.items() if t in pair["companion"]]
    reason = None
    if boards and companions:
      if len(boards) > limits["boards_per_keyboard"] or len(companions) > limits["configurations"]:
        reason = "pairing_limit"
      elif any(n in hold for n in boards):
        reason = "board_size"
      else:
        for n in boards:
          requests[n].append(pair["reader"])
    for name, roles in requests.items():
      for role in roles:
        key = g.files[name]["seal"]
        path = (root / label if many else root) / name
        selected.setdefault(role, {}).setdefault(key, []).append(name)
        files.setdefault((role, key), path)
    joins[label] = dict(files=g.files, roles=g.roles, read=selected, held=hold, pairing_block=reason)
  return dict(raw=fingerprint(manifest), multiple=many, groups=joins), files


def trusted(folder, expected, identity):
  check(
    not folder.is_symlink() and folder.is_dir() and {p.name for p in folder.iterdir()} == {"read", "index.json"},
    "Unexpected observation folder",
  )
  index = folder / "index.json"
  check(
    not index.is_symlink() and index.stat().st_nlink == 1 and expected and file_sha(index) == expected,
    "External observation receipt required",
  )
  data = read(index)
  check(
    data["format"] == FORMAT
    and data["identity"] == identity
    and fingerprint(factory.inventory(folder / "read")) == data["tree"]
    and file_sha(index) == expected,
    "Reader, evidence or partition changed",
  )
  return data["entries"]


def opened(folder, role, key, identity, expected):
  path = destination(folder / "read", role, key)
  check(file_sha(path) == expected["file"], "Different observation")
  document = read(path)
  check(
    document["source"] == key
    and document["identity"] == identity
    and document["reader"] == role
    and document["record"]["status"] == expected["status"]
    and file_sha(path) == expected["file"],
    "Provenance drift",
  )
  return document["record"]


def store(folder, role, key, out, elapsed, prior=False):
  h = dump(destination(folder / "read", role, key), out)
  return dict(file=h, ms=elapsed, status=out["record"]["status"], reason=out["record"].get("reason"), reused=prior)


def observations(requests, folder, policy, workers, origins=(), prior=None, progress=False):
  check(1 <= workers <= ROUTES["limits"]["workers"], "Unsupported concurrency")
  identity = method(policy)
  start = monotonic()
  cache = trusted(*prior, identity) if prior else {}
  (folder / "read").mkdir(parents=True)
  entries = {}
  options = {k: policy[k] for k in ("profile", "native")}
  work = []
  for (role, key), path in sorted(requests.items()):
    before = cache.get(role, {}).get(key)
    if before and before["status"] != "error":
      t = monotonic()
      value = opened(prior[0], role, key, identity, before)
      doc = dict(source=key, identity=identity, reader=role, record=value)
      row = store(folder, role, key, doc, round((monotonic() - t) * 1e3, 5), True)
      check(row["file"] == before["file"], "Unstable observation encoding")
      entries.setdefault(role, {})[key] = row
    else:
      work.append((role, key, path, identity, options))

  def install(results):
    for i, (doc, ms) in enumerate(results):
      role, key = work[i][:2]
      check(doc["reader"] == role and doc["source"] == key and doc["identity"] == identity, "Mismatched reader result")
      entries.setdefault(role, {})[key] = store(folder, role, key, doc, ms)
      if progress and ((i + 1) % 50 == 0 or i + 1 == len(work)):
        print("material", i + 1, len(work), role, round(monotonic() - start, 3), file=sys.stderr, flush=True)

  if workers == 1 or len(work) < 2:
    install(map(bridge.observe, work))
  else:
    with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as pool:
      install(pool.map(bridge.observe, work))
  if prior:
    trusted(*prior, identity)
  check({(role, key) for role, d in entries.items() for key in d} == requests.keys(), "Lost or extra media")
  elapsed = round(monotonic() - start, 6)
  counts = {k: dict(Counter(r["status"] for r in d.values())) for k, d in entries.items()}
  pin = dump(
    folder / "index.json",
    dict(
      format=FORMAT,
      identity=identity,
      entries=entries,
      tree=fingerprint(factory.inventory(folder / "read")),
      elapsed=elapsed,
      counts=counts,
      workers=workers,
      parent=prior[1] if prior else None,
      origins=list(origins),
    ),
  )
  return dict(receipt=pin, identity=identity, entries=entries, counts=counts, elapsed=elapsed)


def warm(roots, out, workers, expected=None):
  check(0 < len(roots) <= 128 and len(set(p.resolve() for p in roots)) == len(roots), "Check input directories")
  for p in roots:
    factory.separate(p, out)
  check(not out.exists() and not out.is_symlink(), "Choose an unused destination")
  policy = freeze()
  current = method(policy)
  check(expected is None or expected == current, "Reader drift")
  manifest = []
  requests = {}
  for p in roots:
    group, files = plan(p)
    manifest.append(fingerprint(group))
    requests.update(files)
  out.parent.mkdir(parents=True, exist_ok=True)
  with TemporaryDirectory(dir=out.parent) as tmp:
    dest = Path(tmp) / "result"
    summary = observations(requests, dest, policy, workers, manifest, progress=True)
    check(
      [fingerprint(plan(p)[0]) for p in roots] == manifest and current == method(freeze()), "Material or tools changed"
    )
    trusted(dest, summary["receipt"], current)
    check(not out.exists() and not out.is_symlink(), "Occupied destination")
    dest.rename(out)
  return {k: v for k, v in summary.items() if k != "entries"}


if __name__ == "__main__":
  from argparse import ArgumentParser
  import json

  a = ArgumentParser(description=__doc__)
  a.add_argument("out", type=Path)
  a.add_argument("sources", type=Path, nargs="+")
  a.add_argument("--workers", type=int, default=2)
  a.add_argument("--expect")
  b = a.parse_args()
  print(json.dumps(warm(b.sources, b.out, b.workers, b.expect)))
