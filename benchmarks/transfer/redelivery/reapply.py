"""Time frozen partial delivery on complete engineering origins under an external release pin."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import standard as before  # noqa:E402
from standard import roster, read, file_sha, seal, check, replay  # noqa:E402
from register import TOOLS, cluster, fingerprint, traced  # noqa:E402

sys.path.insert(0, str(TOOLS / "redelivery"))
import selective  # noqa:E402

sys.path[:0] = [str(TOOLS / d) for d in ("stock", "registration")]
import cut_study  # noqa:E402
import registered_study  # noqa:E402

MODELS = dict(clearance=cut_study, declared=registered_study, paired=registered_study)
PHASES = ("dev", "first", "second")


def locate(base, kind, phase):
  if kind == "clearance":
    root = base / "stock35/cuts/release" / phase
    return root, root.with_suffix(".json")
  return base / "align37/tiers" / kind / phase, base / "align37/tiers" / (phase + ".json")


def binding(base, kind, phase):
  root, file = locate(base, kind, phase)
  name = "transfer-" + ("35/cuts/release/" if kind == "clearance" else "37/tiers/") + phase + ".json"
  check(file_sha(file) == file_sha(HERE.parent / "evidence" / name), "Release not registered in the catalogue")
  card = read(file)
  stamp = card["group"] if kind == "clearance" else card["releases"][kind]
  check(card["phase"] == phase and stamp["engine"] == traced.policy(traced.Driver(MODELS[kind], [])), "Wrong evaluator")
  if kind == "clearance":
    origins = {k: k for k in stamp["entries"]}
  else:
    f = base / "align37/firmware.json"
    check(file_sha(f) == file_sha(HERE.parent / "evidence/transfer-37/firmware.json"), "Different identities")
    configs = read(f)["configurations"]
    origins = {}
    for key, row in card["records"].items():
      meta = configs[key]
      check(meta["phase"] == phase, "Leak across groups")
      for side, k in row["slots"].items():
        if (side == "all") != (kind == "declared"):
          continue
        check(k not in origins, "Duplicate identity")
        origins[k] = fingerprint(meta["name"]) if meta["name"] else meta["source"]["raw"]
  check(origins.keys() == stamp["entries"].keys(), "Unregistered component")
  # Select whole origins, using the pre-existing selector only for sampling.
  families = {k: traced.lib.encode(dict(source=origin)) for k, origin in origins.items()}
  sampled = roster.select(kind + "-" + phase, stamp, families)
  blobs = {}
  for k in stamp["entries"]:
    path = root / "materials" / fingerprint(k)[7:39]
    check(path.is_file() and not path.is_symlink(), "Missing material")
    blobs[k] = path.read_bytes()
  g = cluster.Group(MODELS[kind], blobs, root, stamp["engine"])
  check(g.selection == stamp["selection"] and (not blobs or g.result.is_dir()), "Replaced material")
  g.restored(stamp)
  spec = dict(
    kind=kind, phase=phase, version=file_sha(file), release=stamp["release"], source=fingerprint(origins), **sampled
  )
  return g, stamp, spec


def policy():
  return dict(
    scripts={
      f.name: file_sha(f) for f in [Path(m.__file__) for m in (roster, before, replay)] + [HERE / "protocol.md"]
    },
    tool=file_sha(Path(__file__)),
    protocol=file_sha(HERE / "extension.md"),
    engine=selective.producer(),
  )


def enroll(w):
  data = {}
  for kind in MODELS:
    for phase in PHASES:
      _, _, r = binding(w.parent, kind, phase)
      data[kind + "-" + phase] = r
  return dict(method=policy(), groups=data, format="texsys.redelivery.downstream/1")


def trial(w, name, g, stamp, enrollment):
  rows = {}
  with TemporaryDirectory(dir=w) as d:
    cold = None
    if g.items:
      cold = replay.build(g, Path(d) / "cold")
      before.check_run(g, stamp, cold, 0)
  for key, event in enrollment["events"].items():
    with TemporaryDirectory(dir=w) as d:
      root = Path(d)
      prior = before.prior(g, event, root)
      check(prior[1] != stamp["release"], "Input change suppressed")
      pair = {}
      for method in event["order"]:
        if method == "standard":
          row = replay.build(g, root / method, prior)
        else:
          row = selective.build(
            g.driver, g.src, root / method, g.engine, selective.producer(), prior, expected=stamp["release"]
          )
        before.check_run(g, stamp, row, len(g.items) - len(event["removed"]))
        pair[method] = row
      inventories = [selective.delta.harbor_pack.inventory(root / m / "release") for m in event["order"]]
      check(
        inventories[0] == inventories[1]
        and pair["selective"]["retained"] + pair["selective"]["minted"] == enrollment["classes"],
        "Different publication",
      )
      rows[key] = dict(
        before=prior[1],
        order=event["order"],
        members=len(inventories[0]),
        inventory=fingerprint(inventories[0]),
        **pair,
      )
      print(name, len(rows), len(enrollment["events"]), flush=True)
  g.restored(stamp)
  return dict(cold=cold, events=rows)


def run(w, pin):
  path = w / "extension.json"
  check(file_sha(path) == pin, "Unknown snapshot")
  cfg = read(path)
  check(cfg["method"] == policy(), "Program changed")
  for name, ref in cfg["groups"].items():
    file = w / "extension" / (name + ".json")
    g, stamp, current = binding(w.parent, ref["kind"], ref["phase"])
    check(ref == current, "Different events")
    if file.exists():
      check(
        read(file)["method"] == pin and read(file)["events"].keys() == current["events"].keys(), "Stale event record"
      )
      continue
    result = trial(w, name, g, stamp, current)
    check(cfg["method"] == policy() and file_sha(path) == pin, "Changed experiment")
    print(name, seal(file, dict(method=pin, group=name, **result)), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--pin")
  a = p.parse_args()
  w = a.home.resolve()
  if a.pin:
    run(w, a.pin)
  else:
    print(seal(w / "extension.json", enroll(w)), flush=True)
