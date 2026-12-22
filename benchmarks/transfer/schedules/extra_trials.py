"""Run the locked physical tasks on evidence missed by the table reader."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import augment as extra  # noqa:E402
import blind as adversarial  # noqa:E402
from augment import check, read, seal, file_sha, STUDIES, trials  # noqa:E402

DEV = {
  "dualfeed": "sha256:56bbf56de010e8bce932ddbed7be8c92d8b707e64f2c8a773352e5220efe7548",
  "central": "sha256:ea7ed358fe984f97d27daa4dd53c4a93eba92ea4ae6ee10021b88e74c3238c44",
}
REVIEW = {
  "dualfeed": "sha256:47ebef7b143b28f468e41caf8420f80993a68f58be3ce2d4a433cdae429fa026",
  "central": "sha256:c4eab5e10b4543ec83faaf33b2b374dd9d8545dcc4e0553fe49d7afad98dbe51",
}


def method(w):
  plan = trials.control(w.parent / "pages34", extra.LEGACY)
  extra.reader()
  for name in STUDIES:
    root = w / "release" / name
    ref = root / "dev-review.json"
    check(file_sha(root / "dev.json") == DEV[name] and file_sha(ref) == REVIEW[name], "Changed development data")
    d = read(ref)
    check(d.get("pin", d.get("release")) == DEV[name], "Mismatched review")
    check(read(root / "dev.json")["group"]["engine"] == plan["studies"][name]["engine"], "Mismatched evaluator")
    if name == "central":
      check(
        all(
          x["admitted_only"]["n"] == 0
          for v in d["classes"].values()
          for c in v["comparisons"].values()
          for x in c.values()
        ),
        "Possible over-acceptance",
      )
  paths = [
    HERE / n
    for n in (
      "supplement.md",
      "augment.py",
      "read_clauses.py",
      "extra_cost.py",
      "extra_trials.py",
      "recheck_transfer.py",
      "test_augment.py",
    )
  ]
  paths.append(extra.supplement.APP / "test_clauses.py")
  return dict(
    format="texsys.supplement.method/1",
    previous=extra.LEGACY,
    reader=extra.SENSOR,
    observed=extra.SEEN,
    development=DEV,
    review=REVIEW,
    programs=trials.transport.programs(paths),
    studies=plan["studies"],
  )


def control(w, pin):
  f = w / "method.json"
  check(file_sha(f) == pin and read(f) == method(w), "Changed protocol")
  return read(f)


def items(group, stamp, policy, p):
  root = group.restored(stamp)
  entries = []
  for e in stamp["entries"].values():
    if not e.get("task"):
      continue
    packet = read(root / "parts" / e["subject"] / "packet.json")
    check(packet["profile"]["digest"] == e["contract"], "Missing provenance")
    entries.append(
      dict(form=e["form"], rule=packet["profile"]["recipe"], **{k: e["metrics"][k] for k in ("value", "count", "ties")})
    )
  pin = None
  if entries:
    ref = group.home.parent / ("trial-" + p) / "audit/review.json"
    journal = read(ref)
    check(
      journal["protocol"] == policy and len(journal["groups"][p]["actions"]) == stamp["summary"]["classes"],
      "Model evaluation missing",
    )
    pin = file_sha(ref)
  return entries, pin


def fit(w, name, g, stamp, policy):
  data, model = items(g, stamp, policy, "dev")
  results = adversarial.open_loop.build(
    g.study, data, adversarial.power_options if name == "dualfeed" else adversarial.frozen.cooling_options
  )
  doc = dict(format="texsys.supplement.blind/1", domain=name, training=DEV[name], model=model, policy=policy, **results)
  print(seal(w / "release" / name / "constant.json", doc), flush=True)


def transfer(w, name, g, stamp, policy, pin, locked):
  base = w / "release" / name
  ref = base / "constant.json"
  check(file_sha(ref) == locked, "Changed predictor")
  model = read(ref)
  check(
    model["domain"] == name and model["training"] == DEV[name] and model["policy"] == policy, "Different fitting data"
  )
  original, dev = extra.release(w, "dev", name, None, None, DEV[name])
  previous = read(w.parent / "pages34/release" / name / "dev.json")["group"]["entries"]
  known = {r["form"] for r in previous.values() if r.get("task")}
  seen = set()
  out = {}
  for phase, source, group, batch in [("dev", DEV[name], original, dev), ("second", pin, g, stamp)]:
    data, review = items(group, batch, policy, phase)
    results = adversarial.replay_rejections.checked(group.study, data, model, seen)
    if phase == "dev":
      check(review == model["model"], "Changed model evaluation")
      for goal, col in (("pass", "passed"), ("optimal", "optimal")):
        for x, y in zip(results[goal], model["goals"][goal]["choices"], strict=True):
          check(x["records"][col] == y["records"] and x["all_classes"][col] == y["classes"], "Inconsistent training")
    classes = {x["form"] for x in data}
    out[phase] = dict(
      release=source,
      model=review,
      results=results,
      prior_forms=len(classes & known),
      novel_forms=len(classes - known - seen),
    )
    seen.update(classes)
  report = dict(format="texsys.supplement.blind.transfer/1", policy=policy, domain=name, plans=locked, stages=out)
  print(seal(base / "replay.json", report), flush=True)


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("freeze", "issue", "package", "inputs", "execute", "audit", "fit", "after"))
  p.add_argument("--phase", choices=extra.STAGES)
  p.add_argument("--study", choices=STUDIES)
  for arg in ("policy", "second", "release", "trial", "locked"):
    p.add_argument("--" + arg)
  a = p.parse_args()
  w = a.home.resolve()
  if a.action == "freeze":
    print(seal(w / "method.json", method(w)), flush=True)
    return
  stage = a.phase
  name = a.study
  plan = control(w, a.policy)["studies"][name]
  root = w / "release" / name
  if a.action == "issue":
    check(stage == "second" and a.second and not a.release, "Invalid holdout")
    extra.release(w, stage, name, a.second, a.policy)
    return
  check(a.release and (stage != "dev" or a.release == DEV[name]), "Unpinned release")
  g, stamp = extra.release(w, stage, name, a.second, a.policy if stage != "dev" else None, a.release)
  if a.action == "after":
    check(stage == "second" and a.locked, "Missing predictor")
    transfer(w, name, g, stamp, a.policy, a.release, a.locked)
    return
  if not stamp["summary"]["classes"]:
    print("empty", flush=True)
    return
  if a.action == "fit":
    check(stage == "dev", "Only fit on development")
    fit(w, name, g, stamp, a.policy)
    return
  if a.action == "package":
    trials.transport.archive(g.restored(stamp), g, stamp, "v34x-" + name + "-library-" + stage, root)
    return
  fn = trials.sizing if name == "dualfeed" else trials.old.fixed
  session = trials.transport.session(g, stamp, plan, a.policy, root, stage, fn, "34x-" + name)
  if a.action == "inputs":
    session.inputs()
  elif a.action == "execute":
    trials.custody.retain(session, a.trial)
  else:
    trials.custody.manifest(session, a.trial)
    session.audit(a.trial)


if __name__ == "__main__":
  main()
