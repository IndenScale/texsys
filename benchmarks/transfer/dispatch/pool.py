"""Seal an unlabelled, intentionally mixed inbox. Preserve grouping, bytes and the order of ancestors only."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile
from time import monotonic
from unicodedata import normalize

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(TOOLS / "targets"), str(TOOLS / "fabrics")]
import focus  # noqa:E402
import ports  # noqa:E402
from focus import check, read, file_sha, fingerprint, dump  # noqa:E402

OLD = {
  "views21/pool.json": "sha256:caf12d144b709bdf1e94a49215d8477b03c61d70f43380d1ef2124d86e671321",
  "corpus/qmk_firmware.tgz": "sha256:c3121e0ff4583a63e9d8bc80989dad76d14e525050b0af0af362fa6b1282ff73",
  "planes43/population.json": "sha256:4dcec1940da1943258eafd471674cb770491883885658a4ed8b0498abcb7d637",
  "focus40/method.json": "sha256:b8faf39c4e1af65aabed36f7c6e1dc8c621c25b0fc925f3f182aa39ab95a2b4b",
  "planes43/method.json": "sha256:6233ec53c54118c6fb3a06fe08513fcdcfdb9dfccf3987a956e5aef4b1c39875",
  "panel31/raw/netbox.tgz": "sha256:605c623ebb5363487f00b882ce304c0564acb0b000e8e9aa08f1453a1cb8673f",
  "dispatch44/wireless.tgz": "sha256:50f60e8729a29f57bbbb30dd4ef6ae572d17198b736b52809b369cdc9979b7bb",
}
QMK = "qmk_firmware-8c04f471f6ddb0aefb06230c090d297ef00cfdda/"
WIRELESS = "qmk_firmware-666862cb8123b64a6b96718d739c6203ad99031f/"
NET = "devicetype-library-c42266a9adb1222dd245a389cd94e5e5607f504b/"
PHASES = ("dev", "first", "second")
LEGACY = {"qmk", "ports", "declaration"}


def digest(b):
  return "sha256:" + sha256(b).hexdigest()


def pinned(p, sha):
  check(sha and p.is_file() and not p.is_symlink() and file_sha(p) == sha, "Changed input " + p.name)
  return read(p)


def locked(w):
  for k, v in OLD.items():
    f = w / "wireless.tgz" if k == "dispatch44/wireless.tgz" else w.parent / k
    check(not f.is_symlink() and file_sha(f) == v, "Unexpected source " + k)
  a = read(w.parent / "focus40/method.json")
  b = read(w.parent / "planes43/method.json")
  check(a["compiler"] == focus.freeze()[0] and b["policy"] == ports.policy(), "Previous method drift")
  return dict(declared=a["engine"], planes=fingerprint(b["policy"]))


def members(path, prefix, pattern):
  seen = {}
  with tarfile.open(path, mode="r|gz") as archive:
    for m in archive:
      check(m.name == prefix[:-1] or m.name.startswith(prefix), "Different release")
      k = m.name[len(prefix) :]
      if not re.fullmatch(pattern, k):
        continue
      p = PurePosixPath(k)
      check(
        m.isreg()
        and k == str(p)
        and ".." not in p.parts
        and not p.is_absolute()
        and p not in seen
        and 0 <= m.size <= 4 * 1024**2,
        "Unusable archive member",
      )
      seen[p] = archive.extractfile(m).read()
  return seen


def targets(rows, new):
  if new:
    parents = {a for p in rows for a in p.parents[1:]}
    ends = [p for p in rows if p.parent not in parents]
  else:
    ends = [p for p in rows if p.name == "keyboard.json"]
  for p in sorted(ends):
    sequence = [a / "info.json" for a in reversed(p.parents) if a / "info.json" in rows]
    if p.name != "info.json":
      sequence.append(p)
    check(sequence[-1] == p and len(sequence) == len(set(sequence)), "Incomplete declaration hierarchy")
    yield p, [(str(q), rows[q]) for q in sequence]


def normalized(s):
  return re.sub(r"[^a-z0-9]", "", normalize("NFKC", s).casefold())


def objects(w):
  root = w.parent
  original = pinned(root / "views21/pool.json", OLD["views21/pool.json"])["members"]["qmk"]
  sources = members(root / "corpus/qmk_firmware.tgz", QMK, r"keyboards/(?:.*/)?(?:keyboard|info)\.json")
  check({str(p) for p in sources if p.name == "keyboard.json"} == original.keys(), "Changed QMK population")
  for p, values in targets(sources, False):
    check(original[str(p)]["raw"] == digest(values[-1][1]), "QMK snapshot changed")
    yield "qmk", str(p), p.parts[1], values
  fresh = members(w / "wireless.tgz", WIRELESS, r"keyboards/.*/info\.json")
  for p, values in targets(fresh, True):
    yield "wireless", str(p), "/".join(p.parts[1:3]), values
  prior = read(root / "planes43/population.json")
  for k, r in prior["entries"].items():
    if r["kind"] == "declaration" and int(k[1:9], 16) % 16:
      continue
    check(not r["missing"], "Unexpected gaps")
    values = []
    for n, v in sorted(r["files"].items()):
      f = root / "planes43/originals" / r["batch"] / k / n
      check(not f.is_symlink() and file_sha(f) == v["sha"], "Changed port source")
      values.append((v["member"], f.read_bytes()))
    yield r["kind"], k, r["component"], values
  modules = members(root / "panel31/raw/netbox.tgz", NET, r"module-types/[^/]+/[^/]+\.ya?ml")
  for p, value in sorted(modules.items()):
    vendor = normalized(p.parts[1])
    check(vendor, "Unknown family")
    yield "module", str(p), vendor, [(str(p), value)]


def partition(rows):
  graph = defaultdict(set)
  for k, r in rows.items():
    graph[(r["kind"], r["family"])].add(k)
    for f in r["files"].values():
      graph[f["sha"]].add(k)
  parent = {k: k for k in rows}

  def root(a):
    while a != parent[a]:
      parent[a] = parent[parent[a]]
      a = parent[a]
    return a

  for same in graph.values():
    first = min(same)
    for k in sorted(same):
      x, y = root(k), root(first)
      parent[max(x, y)] = min(x, y)
  components = defaultdict(list)
  for k in sorted(rows):
    components[root(k)].append(k)
  ordered = sorted(((-len(keys), fingerprint(keys), keys) for keys in components.values()))
  counts = defaultdict(Counter)
  for _, name, keys in ordered:
    types = {rows[k]["kind"] for k in keys}
    if types & LEGACY:
      phase = "dev"
    else:
      check(len(types) == 1, "Ambiguous sample type")
      pool = counts[min(types)]
      phase = min(PHASES, key=lambda s: pool[s])
      pool[phase] += len(keys)
    for k in keys:
      rows[k].update(phase=phase, component=name)
  check(all(len({rows[k]["phase"] for k in s}) == 1 for s in graph.values()), "Leaking specimen")


def stage(w):
  started = monotonic()
  engines = locked(w)
  rows = {}
  data = {}
  for kind, name, family, group in objects(w):
    k = "U" + fingerprint([kind, name])[7:31]
    check(group and k not in rows, "Ambiguous group")
    files = {}
    for i, (item, raw) in enumerate(group):
      h = digest(raw)
      check(data.setdefault(h, raw) == raw, "Content collision")
      files[f"f{i:02}"] = dict(member=item, sha=h, bytes=len(raw))
    rows[k] = dict(kind=kind, identity=name, family=family, files=files)
  partition(rows)
  parts = {}
  totals = {}
  for phase in PHASES:
    names = sorted(k for k, v in rows.items() if v["phase"] == phase)
    totals[phase] = dict(Counter(rows[k]["kind"] for k in names))
    for i in range(0, len(names), 240):
      batch = f"{phase}-{i // 240:03}"
      portion = names[i : i + 240]
      parts[batch] = portion
      for key in portion:
        d = w / "raw" / batch / key
        d.mkdir(parents=True)
        rows[key]["batch"] = batch
        for n, v in rows[key]["files"].items():
          with (d / n).open("xb") as f:
            f.write(data[v["sha"]])
  check(sum(len(v) for v in parts.values()) == len(rows), "Lost groups")
  spec = dict(
    format="texsys.dispatch.source/1",
    prior=OLD,
    engines=engines,
    code=file_sha(Path(__file__)),
    protocol=file_sha(HERE / "protocol.md"),
    sources=rows,
    phases=totals,
    batches=parts,
    distinct=len(data),
  )
  marker = dump(w / "population.json", spec)
  dump(w / "inventory.json", dict(receipt=marker, seconds=round(monotonic() - started, 6)))
  print(marker, totals, len(data), flush=True)


def verify(directory, spec, batch):
  check({p.name for p in directory.iterdir()} == set(spec["batches"][batch]), "Missing inbox member")
  for key in spec["batches"][batch]:
    path = directory / key
    info = spec["sources"][key]
    check(
      not path.is_symlink()
      and path.is_dir()
      and info["batch"] == batch
      and all(not f.is_symlink() and f.is_file() for f in path.iterdir())
      and {f.name: file_sha(f) for f in path.iterdir()} == {n: v["sha"] for n, v in info["files"].items()},
      "Different inbox contents",
    )


if __name__ == "__main__":
  ap = ArgumentParser(description=__doc__)
  ap.add_argument("home", type=Path)
  stage(ap.parse_args().home.resolve())
