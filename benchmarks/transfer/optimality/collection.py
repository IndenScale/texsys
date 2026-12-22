"""Freeze the complete new material panel before studying withheld engineering results."""

from argparse import ArgumentParser
from pathlib import Path
import re
import sys
from collections import Counter, defaultdict
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "mixed")]
import roster  # noqa:E402
from roster import read_study, read, expect, digest, write, file_sha, materialize, partition, shield_files  # noqa:E402
from acquire import panel  # noqa:E402

PUBLICATIONS = {
  "t40": ["mlcommons/training_results_v4.0", "6fe954378efe4a1a1bd665550b18ff8f26018def"],
  "t41": ["mlcommons/training_results_v4.1", "b87b9e396f771345d4ef122ba33456304f15228d"],
  "i51": ["mlcommons/inference_results_v5.1", "5ea4f62ef62536e6bf4d78a9b440fb9035ddfb4a"],
}
RANK = "texsys/v19/unseen-family/"
INDEX = "sha256:6067d941ccd5b16cfcd935818dae75779636840dc95f8d294f71ae6f01a61afb"
PROTOCOL = "sha256:a9eb3b1b8f087576b4f21a3e7ae847a59aac836624e2fa4dabfd28f7dbfaf43d"
ENGINE = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"


def pull(dest):
  for kind, (repo, rev) in sorted(PUBLICATIONS.items()):
    start = perf_counter()
    prefix = "(?:closed|open)/" if kind.startswith("i") else ""
    fmt = re.compile(prefix + r"[^/]+/systems/[^/]+\.json")
    tree = panel.tracked(dest / "data" / kind, repo, rev, fmt.fullmatch)
    path = dest / (kind + ".json")
    meta = dict(code=kind, repo=repo, version=rev, entries=tree)
    if path.is_file():
      expect(read(path) == meta, "Different publication")
    else:
      write(path, meta)
    print(kind, len(tree), file_sha(path), round(perf_counter() - start, 3), flush=True)


def products(home):
  earlier = home.parent / "mixed18"
  reg = earlier / "panel/pool.json"
  expect(file_sha(reg) == INDEX and file_sha(earlier / "blinded.json") == PROTOCOL)
  _, pinned = read_study()
  prior = roster.previous()
  for d in read(reg)["records"].values():
    if d["split"] == "reserve" and d["kind"] in pinned:
      item = Path(d["info"]["path"])
      rel = Path(*item.parts[1:])
      prior[d["kind"]].add(rel if d["kind"] == "zmk" else rel.parent)
  for name, n in (("qmk", 40), ("via", 40), ("zmk", 10)):
    cfg = pinned[name]
    top = Path(cfg["prefix"])
    folder = home.parent / "corpus" / cfg["repo"].split("/")[-1]
    archive = folder.with_suffix(".tgz")
    expect(file_sha(archive) == "sha256:" + cfg["sha256"])
    materialize(archive, folder, cfg["commit"])
    if name == "zmk":
      options = [p for p in (folder / top).iterdir() if p.is_dir() and shield_files(p)]
    else:
      options = list((folder / top).rglob("keyboard.json" if name == "qmk" else "*.json"))
    used = {d.relative_to(top).parts[0] for d in prior[name] if d != top}
    if top in prior[name]:
      other = [read(HERE.parent / "intake/panel.json")["entries"].values()]
      for rows in other:
        used.update(Path(d["path"]).name for d in rows if d["kind"] == name and Path(d["path"]).parent == top)
      for sub in panel.SOURCES:
        for row in read_study(HERE.parent / sub)[0].values():
          if row.get("source") == name and "archive" in row:
            rel = Path(row["path"]).relative_to(row["archive"])
            if rel.parent == top:
              used.add(rel.name)
      for d in read(reg)["records"].values():
        if d["split"] == "reserve" and d["kind"] == name:
          rel = Path(*Path(d["info"]["path"]).parts[1:])
          if rel.parent == top:
            used.add(rel.name)
    eligible = defaultdict(list)
    for p in options:
      family = p.relative_to(folder / top).parts[0]
      if family not in used:
        eligible[family].append(p)

    def rank(p):
      return digest((RANK + name + "/" + p.relative_to(folder).as_posix()).encode())

    group = sorted((min(o, key=rank) for o in eligible.values()), key=rank)[:n]
    for p in group:
      rel = p.relative_to(folder)
      files = shield_files(p) if name == "zmk" else [p]
      yield (
        name,
        dict(
          repo=cfg["repo"],
          revision=cfg["commit"],
          member=rel.as_posix(),
          parent=rel.relative_to(top).parts[0],
          eligible_families=len(eligible),
          seen_families=len(used),
        ),
        files,
      )


def build(home):
  path = home / "panel"
  path.mkdir()
  start = perf_counter()
  groups = {}

  def add(kind, info, files):
    gid = "G" + digest((RANK + kind + "/" + info["member"]).encode())[7:27]
    expect(gid not in groups and files, "Duplicate or empty group")
    mapped = {}
    for f in files:
      key = f.name if len(files) > 1 else "source.raw"
      expect(key not in mapped)
      mapped[key] = partition.stream(f, path / "raw" / gid / key)
    groups[gid] = dict(kind=kind, info=info, files=mapped)

  for d in products(home):
    add(*d)
  for kind, (repo, rev) in sorted(PUBLICATIONS.items()):
    data = read(home / (kind + ".json"))
    expect(data["repo"] == repo and data["version"] == rev)
    for rel, oid in sorted(data["entries"].items()):
      f = home / "data" / kind / rel
      import hashlib

      raw = f.read_bytes()
      expect(hashlib.sha1(("blob " + str(len(raw)) + "\0").encode() + raw).hexdigest() == oid, "Modified Git file")
      add(kind, dict(repo=repo, revision=rev, member=rel, oid=oid, parent=rel.split("/")[-3]), [f])
  roster_file = path / "selection.json"
  write(
    roster_file,
    dict(
      format="texsys.performance.selection/1",
      program=file_sha(Path(__file__)),
      protocol=file_sha(HERE / "protocol.md"),
      used=PROTOCOL,
      raw=INDEX,
      salt=RANK,
      engine=ENGINE,
      git={k: file_sha(home / (k + ".json")) for k in PUBLICATIONS},
      records=groups,
      counts=dict(Counter(v["kind"] for v in groups.values())),
    ),
  )
  print(
    file_sha(roster_file),
    len(groups),
    sum(len(v["files"]) for v in groups.values()),
    read(roster_file)["counts"],
    round(perf_counter() - start, 3),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=("pull", "build"))
  a = p.parse_args()
  (pull if a.phase == "pull" else build)(a.home.resolve())
