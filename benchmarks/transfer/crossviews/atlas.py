"""Reserve complete USB vendor sets before disclosing any paired-view or portfolio decisions."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from itertools import combinations
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ENGINE = HERE.parents[2] / "tools/environment_factory/crossviews"
sys.path.insert(0, str(ENGINE))
import readers as rd  # noqa:E402
from readers import file_sha, save, load, intake, check, digest  # noqa:E402

PACKAGES = dict(
  qmk="sha256:655168754dcce33b8bea34f4b2911975d4e01465b8ff54d87e5f78b403b089c0",
  via="sha256:5fba5edf82470b4a7a49dc8538b6952ccc0737bfaec09a7c307c68251f0a3923",
)
POOL = "sha256:6067d941ccd5b16cfcd935818dae75779636840dc95f8d294f71ae6f01a61afb"
SURVEY = "sha256:09628fa0c6f6644cba93657e2370eed5a166b08dc4be696899b12cc62a03094a"
PRIOR = ("", "replication", "external", "unseen", "wiring", "expansion", "facilities", "columns", "systems")
SPLITS = ("dev", "first", "second")
SALT = "texsys/dual/21/"


def older(work):
  pins = {}
  marks = {kind: set() for kind in PACKAGES}
  for sub in PRIOR:
    folder = LAB / sub
    for name in ("sources.json", "pages.sha256", "retrieval.json"):
      if (folder / name).exists():
        pins[str((folder / name).relative_to(LAB))] = file_sha(folder / name)
    rows, _ = intake.read_study(folder)
    for entry in rows.values():
      if entry["source"] in marks:
        marks[entry["source"]].add(Path(entry["path"]).relative_to(entry["archive"]))
  panel = LAB / "intake/panel.json"
  pins["intake/panel.json"] = file_sha(panel)
  for row in load(panel)["entries"].values():
    if row["kind"] in marks:
      marks[row["kind"]].add(Path(row["path"]))
  mixed = work.parent / "mixed18/panel/pool.json"
  survey = work.parent / "bounds19/unseen-first-study.json"
  check([file_sha(p) for p in (mixed, survey)] == [POOL, SURVEY], "Earlier collection drift")
  pins.update(mixed=POOL, survey=SURVEY)
  for row in load(mixed)["records"].values():
    if row["kind"] in marks and "path" in row["info"]:
      marks[row["kind"]].add(Path(*Path(row["info"]["path"]).parts[1:]))
  for row in load(survey, max_bytes=128 << 20)["groups"].values():
    if row["kind"] in marks:
      marks[row["kind"]].add(Path(row["member"]))
  roots = intake.read_study()[1]
  tags = {k: {p.relative_to(roots[k]["prefix"]).parts[0].casefold() for p in paths} for k, paths in marks.items()}
  return pins, tags, marks


def verified(work):
  engine = rd.release()
  materials = {}
  for k, pin in PACKAGES.items():
    name = k + ".json"
    check(all(file_sha(work / d / name) == pin for d in ("catalog", "replay")), "Inconsistent cold read")
    report = load(work / "catalog" / name)
    check(report["kind"] == k and report["reader"] == engine, "Prior revision")
    registry = report["entries"]
    for member, value in registry.items():
      check(value["token"] == digest((k + "/" + member).encode())[7:], "Changed identity")
      path = k + "/" + value["token"] + ".json"
      check(all(file_sha(work / d / path) == value["view"] for d in ("catalog", "replay")), "Altered parser result")
    materials[k] = registry
  return materials


def which(vid, seen):
  if vid is None or vid in seen:
    return "dev"
  return "first" if sha256((SALT + f"{vid:04x}").encode()).digest()[0] < 128 else "second"


def derive(work, materials):
  old, tags, marks = older(work)
  history = set()
  copies = defaultdict(set)
  for kind, rows in materials.items():
    for path, record in rows.items():
      key = record["key"]
      vid = key // 65536 if key is not None else None
      family = Path(path).parts[1].casefold()
      prior = family in tags[kind]
      exact = Path(path) in marks[kind] or (kind == "qmk" and Path(path).parent in marks[kind])
      check(not exact or prior, "Historical file outside its family")
      copies[record["raw"]].add(vid)
      if prior and vid is not None:
        history.add(vid)
      record.update(family=family, older_family=prior, prior=exact, vid=vid)
  repeated = {v for ids in copies.values() if len(ids) > 1 for v in ids if v is not None}
  for rows in materials.values():
    for row in rows.values():
      row["split"] = which(row["vid"], history | repeated)
  usb = defaultdict(list)
  for path, value in materials["qmk"].items():
    if value["key"] is not None:
      usb[value["key"]].append(path)
  joints = {}
  by_split = defaultdict(list)
  for member, value in sorted(materials["via"].items()):
    candidates = sorted(usb[value["key"]])
    scope = value["split"]
    check(all(materials["qmk"][p]["split"] == scope for p in candidates), "Separated configuration")
    uid = "G" + value["token"][:24]
    check(uid not in joints, "Group collision")
    joints[uid] = dict(split=scope, layout=member, firmware=candidates)
    by_split[scope].append(uid)
  stats = {}
  masks = {}
  for split in SPLITS:
    records = {k: [row for row in v.values() if row["split"] == split] for k, v in materials.items()}
    mask = masks[split] = dict(
      directories={k + "/" + r["family"] for k, v in records.items() for r in v},
      vids={r["vid"] for v in records.values() for r in v if r["vid"] is not None},
      contents={r["raw"] for v in records.values() for r in v},
    )
    stats[split] = {
      k: dict(
        total=len(v),
        distinct_keys=len({a["key"] for a in v if a["key"] is not None}),
        unique_files=len({a["raw"] for a in v}),
        prior=sum(a["prior"] for a in v),
        known_directory=sum(a["older_family"] for a in v),
        absent=sum(a["key"] is None for a in v),
        vids=len({a["vid"] for a in v if a["vid"] is not None}),
      )
      for k, v in records.items()
    }
    stats[split].update(
      vendors=len(mask["vids"]),
      count=len(by_split[split]),
      sizes=dict(Counter(str(len(joints[key]["firmware"])) for key in by_split[split])),
    )
    if split != "dev":
      check(
        all(not a["older_family"] and a["vid"] is not None for v in records.values() for a in v),
        "Seen family in a reserve",
      )
  overlap = {}
  for a, b in combinations(SPLITS, 2):
    pairs = overlap[a + "-" + b] = {k: len(v & masks[b][k]) for k, v in masks[a].items()}
    check(not pairs["vids"] and not pairs["contents"], "Crossed raw data")
  return dict(
    format="texsys.dual.cohort/1",
    salt=SALT,
    protocol=file_sha(HERE / "protocol.md"),
    method=file_sha(Path(__file__)),
    sources=PACKAGES,
    history=old,
    prior=len(history),
    mixed_contents=len(repeated),
    members=materials,
    groups=joints,
    summary=stats,
    overlap=overlap,
  )


def main():
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("directory", type=Path)
  root = parser.parse_args().directory.resolve()
  doc = derive(root, verified(root))
  print(save(root / "pool.json", doc), {k: row["count"] for k, row in doc["summary"].items()}, doc["overlap"])


if __name__ == "__main__":
  main()
