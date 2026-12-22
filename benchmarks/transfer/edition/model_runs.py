"""Keep the original control and interpreter for each approved study."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ROOT = HERE.parents[2]
PROTOCOL = {
  "central": "transfer-34/method.json",
  "dualfeed": "transfer-34/method.json",
  "clearance": "transfer-35/cuts/protocol.json",
  "declared": "transfer-37/tiers/declared/study.json",
  "paired": "transfer-37/tiers/paired/study.json",
  "joint": "transfer-39/release/study.json",
}


def adapter(scope):
  # Different historical studies intentionally use different modules named inventory.
  # Only load the registered family in the isolated trial process.
  if scope in ("dualfeed", "central"):
    sys.path.insert(0, str(LAB / "schedules"))
    import trials as sizing

    return sizing.STUDIES[scope], sizing.sizing if scope == "dualfeed" else sizing.old.fixed
  if scope in ("declared", "paired"):
    sys.path.insert(0, str(LAB / "registration"))
    import registered_trials as keys

    return keys.release.study, keys.fixed
  if scope == "joint":
    sys.path.insert(0, str(LAB / "coupling"))
    import joint_trials as old

    return old.issue.study, old.fixed
  if scope == "clearance":
    sys.path.insert(0, str(LAB / "stock"))
    import cut_trials as cuts

    return cuts.study, cuts.fixed
  raise ValueError("Unknown study")


def start(w, s, phase, action, pin, release, trial):
  model, fn = adapter(s)
  import cluster
  import trial_set as tr
  import answer_capture as capture
  from cluster import check, read, file_sha

  def load(p, expected):
    check(expected and p.is_file() and not p.is_symlink() and file_sha(p) == expected, "Changed record " + p.name)
    return read(p)

  method = load(w / "method.json", pin)
  check(
    file_sha(Path(__file__)) == method["scripts"]["model_runs.py"]
    and method["format"] == "texsys.edition.experiment/1",
    "Changed trial code",
  )
  entry = method["controls"][s]
  check(entry["file"] == PROTOCOL[s], "Wrong study")
  config = load(LAB / "evidence" / entry["file"], entry["stamp"])
  check(all(file_sha(ROOT / k) == v for k, v in config["programs"].items()), "Changed controls")
  c = config["studies"][s] if "studies" in config else config
  check(
    c["engine"] == method["compiler"]["scopes"][s] and c["model"] == tr.paired.paired.settings(model.proof),
    "Inference or evaluator drift",
  )
  if action == "check":
    print(s, c["engine"], flush=True)
    return
  trialset = load(w / (phase + ".json"), release)
  check(trialset["method"] == pin and trialset["phase"] == phase, "Wrong cohort")
  r = w / "collection" / phase
  meta = load(r / "edition.json", trialset["edition"])
  check(
    meta["method"] == cluster.fingerprint(method["compiler"]) and not meta["product_release"], "Different publisher"
  )
  root = r / s
  record = load(root / "record.json", meta["scopes"][s])
  stamp = record["stamp"]
  if not stamp["summary"]["classes"]:
    check(not stamp["summary"]["records"], "Unrepresented registrations")
    print("empty", flush=True)
    return
  items = {k: (root / "materials" / cluster.fingerprint(k)[7:39]).read_bytes() for k in stamp["entries"]}
  g = cluster.Group(model, items, root, c["engine"])
  g.restored(stamp)
  check(stamp["release"] == trialset["scopes"][s]["release"], "Changed selection")

  def fixed(rule, common):
    return fn(rule, common, config["blind"]["choice"]) if s == "clearance" else fn(rule, common)

  dest = w / "models" / s
  dest.mkdir(parents=True, exist_ok=True)
  session = tr.session(g, stamp, c, pin, dest, phase, fixed, "42-" + s)
  if action == "inputs":
    session.inputs()
  elif action == "execute":
    capture.retain(session, trial)
  elif action == "audit":
    capture.manifest(session, trial)
    session.audit(trial)
  else:
    raise ValueError("No such action")


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("scope", choices=PROTOCOL)
  p.add_argument("action", choices=("check", "inputs", "execute", "audit"))
  p.add_argument("--method", required=True)
  p.add_argument("--phase", choices=("first", "second"))
  p.add_argument("--release")
  p.add_argument("--trial")
  a = p.parse_args()
  if a.action != "check" and not (a.phase and a.release):
    p.error("Missing cohort")
  start(a.home.resolve(), a.scope, a.phase, a.action, a.method, a.release, a.trial)
