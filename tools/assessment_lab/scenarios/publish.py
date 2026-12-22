"""Reopen complete releases and prepare lossless projections for independent offline calculation."""

from collections import Counter, defaultdict
from argparse import ArgumentParser
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import projection as project  # noqa:E402
from instruments import EVIDENCE, MODELS, cluster, check, fingerprint, file_sha, read, dump  # noqa:E402
import clearance_runs as vectors  # noqa:E402

PHASES = ("dev", "first", "second")


def source(pins, base, location, stem):
  f = location / (stem + ".json")
  link = base + "/" + stem + ".json"
  expected = EVIDENCE / link
  check(not f.is_symlink() and file_sha(f) == file_sha(expected), "Published snapshot changed " + link)
  pins[link] = file_sha(expected)
  return read(f)


def packet_root(scope, home, stamp):
  blobs = {}
  for k in stamp["entries"]:
    f = home / "materials" / fingerprint(k)[7:39]
    check(f.is_file() and not f.is_symlink(), "Missing original observation")
    blobs[k] = f.read_bytes()
  g = cluster.Group(MODELS[scope], blobs, home, stamp["engine"])
  return g.restored(stamp)


def hands(w, pins, phase):
  folder = w / "align37"
  corpus = source(pins, "transfer-37", folder, "firmware")["configurations"]
  forms = source(pins, "transfer-37", folder, "tiers/" + phase)
  check(
    forms["phase"] == phase and forms["records"].keys() == {k for k, r in corpus.items() if r["phase"] == phase},
    "Wrong firmware cohort",
  )
  records = {scope: {} for scope in forms["releases"]}
  for k, obs in forms["records"].items():
    entry = corpus[k]
    for role, key in obs["slots"].items():
      scope = "declared" if role == "all" else "paired"
      if role != "all":
        [proof] = [r for r in obs["paired"]["items"] if r["role"] == role]
      else:
        proof = None
      origin = dict(
        name=" · ".join(entry["name"]) if entry["name"] else k,
        locator=k,
        side=role,
        source=entry["source"]["raw"],
        wiring=proof["circuit"] if proof else entry["declared"]["pins"],
        board=proof["source"] if proof else None,
        guide=entry["guide"],
        expression=fingerprint(proof["facts"] if proof else obs["declared"]),
      )
      check(key not in records[scope], "Repeated keyboard binding")
      records[scope][key] = origin, None
  for scope, stamp in forms["releases"].items():
    yield scope, phase, folder / "tiers" / scope / phase, stamp, records[scope]


def plant(w, pins):
  folder = w / "joint39"
  roster = source(pins, "transfer-39", folder, "release/dev")
  raw = source(pins, "transfer-39", folder, "original")
  rows = {}
  for name, pin in raw["sources"].items():
    items = source(pins, "transfer-39", folder, "original/" + name)
    check(file_sha(folder / "original" / (name + ".json")) == pin, "Changed single-scope references")
    for k, q in items["records"].items():
      if q["blocked"]:
        check(k not in roster["group"]["entries"], "Unverified parent")
        continue
      printout = roster["checks"][k]
      check(
        k not in rows and printout["claim"] == q["inputs"]["locator"] and k in roster["sources"][q["parent"]]["scopes"],
        "Unlinked facility",
      )
      meta = dict(
        name=q["identity"],
        locator=q["parent"],
        page=q["scope"][1],
        kind=q["group"],
        source=q["inputs"]["source"],
        scope=q["scope"],
        load=q["inputs"]["load"],
        separate={n: v["plan"] for n, v in q["witnesses"].items()},
        permitted=printout["old_wiring"],
        parents={n: v["contract"] for n, v in q["witnesses"].items()},
        trace=printout["claim"],
      )
      rows[k] = meta, None
  yield "joint", "dev", folder / "release/dev", roster["group"], rows


def plates(w, pins, phase):
  folder = w / "stock35"
  roster = source(pins, "transfer-35", folder, "cuts/release/" + phase)
  library = source(pins, "transfer-35", folder, "pool")
  receipt = source(pins, "transfer-35", folder, "cuts/" + phase)
  trace, source_rows = vectors.inputs(folder, phase)
  check(
    roster["fields"] == file_sha(folder / "cuts" / (phase + ".json"))
    and trace == receipt["inputs"]
    and source_rows.keys() == receipt["records"].keys(),
    "Missing side projection",
  )
  members = defaultdict(list)
  for uid, g in roster["projects"].items():
    doc = library["entries"][uid]
    for k in g["issued"]:
      for name, part in doc["files"].items():
        if k == part["sha"] and name.endswith(".kicad_pcb"):
          members[k].append([doc["key"], part["member"]])
  rows = {}
  for k, r in roster["group"]["entries"].items():
    if not r.get("task"):
      rows[k] = None, None
      continue
    aliases = sorted(members[k])
    check(aliases, "No repository")
    (directory, key, receipt_row, geometry, _) = source_rows[k]
    faces, width, height = vectors.old.reconstruct(directory, key, receipt_row, geometry)
    projection = receipt["records"][k]
    check(
      [width, height] == [5 * x for x in projection["facts"]["frame"]]
      and r["observation"] == fingerprint(projection["facts"])
      and projection["witness"] == receipt_row["record"],
      "Contour does not back this contract",
    )
    rows[k] = (
      dict(
        name=aliases[0][0],
        locator=aliases[0][1],
        aliases=aliases,
        source=k,
        witness=projection["witness"],
        views=geometry["audit"]["views"],
        verification=fingerprint(projection["verification"]),
      ),
      faces,
    )
  yield "clearance", phase, folder / "cuts/release" / phase, roster["group"], rows


def inventory(w, pins):
  yield from plant(w, pins)
  for phase in PHASES:
    yield from hands(w, pins, phase)
  for phase in PHASES:
    yield from plates(w, pins, phase)


def publish(w, out):
  check(not out.exists(), "Choose unused projection location")
  rules = project.closure()
  sources = {}
  records = {}
  tags = {}
  coverage = []
  curves = Counter()
  for scope, phase, home, stamp, materials in inventory(w, sources):
    root = packet_root(scope, home, stamp)
    check(
      materials.keys() == stamp["entries"].keys() and stamp["engine"] == rules["evaluators"][scope],
      "Incomplete catalog",
    )
    counts = Counter()
    for key, r in stamp["entries"].items():
      if not r.get("task"):
        continue
      original, faces = materials[key]
      packet = read(root / "parts" / r["subject"] / "packet.json")
      if "expression" in original:
        check(original["expression"] == r["observation"], "Wrong keyboard assignment")
      uid = fingerprint([scope, phase, key, r["contract"]])[7:31]
      check(uid not in records, "Ambiguous identifier")
      entry = project.record(scope, r, packet, original, phase, stamp["engine"], faces)
      records[uid] = entry
      tags[uid] = project.freeze(entry)
      counts["tasks"] += 1
      for v in entry["options"].values():
        counts[v["decision"]["status"]] += 1
        if scope == "joint":
          curves["scenarios"] += len(v["view"]["states"])
        elif scope == "clearance":
          curves["view_pairs"] += 9
        else:
          for row in v["view"]["layouts"]:
            curves["opens"] += row["faults"]["opens"]
            curves["swaps"] += row["faults"]["transpositions"]
            curves["steps"] += len(row["program"])
    check(
      counts["tasks"] == stamp["summary"]["records"] and packet_root(scope, home, stamp) == root,
      "Not all release members accounted for",
    )
    coverage.append(dict(scope=scope, phase=phase, receipt=stamp["release"], **dict(counts)))
    print(scope, phase, counts, flush=True)
  check(project.closure() == rules, "Scorer changed during export")
  rulebook = dict(closure=rules, inputs=sources, issuer=file_sha(Path(__file__)))
  identity = fingerprint(rulebook)
  out.mkdir(parents=True)
  blob = dump(out / "scenarios.json", dict(identity=identity, scenarios=records))
  release = dict(**rulebook, identity=identity, content=blob, records=tags, counts=coverage, measurements=dict(curves))
  pin = dump(out / "approval.json", release)
  print(pin, blob, len(records), curves, flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("work", type=Path)
  parser.add_argument("output", type=Path)
  args = parser.parse_args()
  publish(args.work.resolve(), args.output.resolve())
