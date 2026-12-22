"""Compare matching historical actions under two independently bound contracts. Do not infer counterfactual model behavior."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import history_archive as ht  # noqa:E402
from history_archive import check, fingerprint as pin, MODELS, view, file_sha, ROOT, EVIDENCE, runner  # noqa:E402

EXPERIMENT = "sha256:2516f8e4438808e34d703ef83949ac063f5c51292dbbb229e23ede78dccb7890"
REVISION = "sha256:936aea104187beaef36b1949d932b13c2eb107790214a363c2f00a4410eb0bc4"
PHASES = ("dev", "first", "second")


def policy():
  trial = ht.sealed(EVIDENCE / "transfer-42/method.json", EXPERIMENT)
  scope = {k: view.traced.policy(view.traced.Driver(v, [])) for k, v in MODELS.items()}
  files = (
    Path(__file__),
    Path(ht.__file__),
    Path(view.__file__),
    Path(ht.extract.__file__),
    Path(ht.answer_capture.__file__),
    Path(ht.vr.__file__),
    ROOT / "tools/environment_factory/collection/uv.lock",
  )
  check(
    file_sha(HERE / "replay.md") == REVISION and scope == trial["compiler"]["scopes"] and scope.keys() == ht.RAW.keys(),
    "Wrong execution context",
  )
  return dict(
    format="texsys.reissue.offline/1",
    edition=EXPERIMENT,
    revision=REVISION,
    files={str(k.relative_to(ROOT)): file_sha(k) for k in files},
    engines=scope,
    readers={k: runner.code_pins(m.proof) for k, m in MODELS.items()},
    inputs=ht.history_pins(),
  )


def evaluate(scope, task, move):
  return view.evaluate(scope, task["profile"], task["certificate"], move, visual=False)


def visible(h):
  result = {k: h[k] for k in ("status", "reward", "quality", "metrics", "issue", "digest")}
  errors = [c for c in h["checks"] if c["status"] != "pass"]
  return dict(**result, issues=errors[:6], rejected_observations=len(errors))


def score(c):
  h = c["decision"]
  merit = c["merit"]
  card = {
    k: h[k] for k in ("status", "issue", "candidate", "quality", "metrics", "reward", "checks", "product_release")
  }
  card["merit"] = {k: merit[k] for k in ("rewards", "exact_ratio", "bound", "value", "gap", "quality_available")}
  return dict(
    decision=h["digest"],
    merit=merit["digest"],
    outcome=pin(card),
    feedback=pin(runner.active.normalize_feedback(visible(h))),
    checks=pin(h["checks"]),
    status=h["status"],
    rewards=merit["rewards"],
    value=merit["value"],
    gap=merit["gap"],
    bound=merit["bound"],
  )


def replay(scope, original, current, sub):
  report = {k: sub[k] for k in ("request", "response", "status", "index")}
  if report["status"] == "protocol":
    check(
      sub["authority"] is None and sub["move"] is None and sub["feedback"].keys() == {"invalid_action"},
      "Unclear protocol failure",
    )
    return dict(**report, feedback=pin(sub["feedback"]))
  a = evaluate(scope, original, sub["move"])
  b = evaluate(scope, current, sub["move"])
  old = score(a)
  new = score(b)
  check(
    pin(visible(a["decision"])) == pin(sub["authority"])
    and old["status"] == sub["status"]
    and old["feedback"] == pin(sub["feedback"]),
    "Cannot restore submitted action",
  )
  same = all(old[t] == new[t] for t in ("outcome", "feedback"))
  return dict(**report, move=pin(sub["move"]), old=old, new=new, same=same)


def inputs(base, root, scope, phase, entry, release):
  if not entry["classes"]:
    check(entry["archive"] is None and not entry["tasks"], "Missing task archive")
    return {}
  prefix = f"v42-{scope}-library-{phase}"
  receipt = ht.sealed(base / f"bundles/{phase}/bundle-{prefix}.json", entry["archive"])
  check(receipt["engine"] == entry["engine"] and receipt["release"] == entry["release"], "Wrong dataset")
  cohort = ht.archive(root, "texsys-harbor-" + prefix + ".tar.gz", receipt["data"], ht.TASK_FILES) / "primary"
  qa = (cohort / "qa.json").json()["results"]
  check(len(qa) == entry["classes"], "Missing representative")
  stamp = ht.sealed(base / f"collection/{phase}/{scope}/record.json", release["scopes"][scope])["stamp"]
  check(stamp["release"] == receipt["release"] and stamp["summary"] == receipt["summary"], "Different scope")
  keys = {v["task"]: k for k, v in stamp["entries"].items() if "task" in v}
  issued = {t: stamp["entries"][k] for t, k in keys.items()}
  check(
    len(issued) == entry["tasks"] and sorted(issued[k]["form"] for k in qa) == entry["forms"],
    "Wrong decision partition",
  )
  out = {}
  for k, data in qa.items():
    row = cohort / "tasks" / k
    obj = ht.task(row)
    v = issued[k]
    check(
      data["contract"] == obj["profile"]["digest"] == v["contract"]
      and obj["profile"]["source"]["extractor"] == entry["engine"],
      "Wrong contract",
    )
    pos = score(evaluate(scope, obj, (row / "solution/design.json").json()))
    check(
      pos["decision"] == data["controls"]["reference"]["digest"] and pos["rewards"]["at_bound"] == 1,
      "Reference changed",
    )
    location = base / f"collection/{phase}/{scope}/materials" / pin(keys[k])[7:39]
    material = ht.sealed(location, obj["profile"]["source"]["seal"])
    check(pin(material["facts"]) == obj["profile"]["source"]["facts"], "Unlinked raw subject")
    obj.update(
      reference=pos,
      form=v["form"],
      primary=[material["source"], material["scope"]],
      witness={k: v for k, v in material.items() if k != "facts"},
    )
    token = obj["link"]["observation"]
    check(token not in out, "Conflicting public observations")
    out[token] = obj
  return out


def replay_scope(root, config, name, current):
  tables = {}
  for token, entry in sorted(current.items()):
    tables[entry["task"]] = dict(
      form=entry["form"],
      primary=entry["primary"],
      witness=entry["witness"],
      link=entry["link"],
      control=entry["reference"],
      matches=[],
      excluded=[],
    )
  counts = Counter(targets=len(current))
  ratios = defaultdict(Counter)
  for key, meta, review, turns, links in ht.catalogue(config["inputs"], name):
    counts["prior_tasks"] += len(links)
    chosen = [(k, v) for k, v in links.items() if v["observation"] in current]
    if not chosen:
      continue
    old, archives, session, events = ht.open_trials(root, meta, review, turns, links)
    sources = ht.raw_origins(meta)
    for task, connection in chosen:
      entry = current[connection["observation"]]
      value = tables[entry["task"]]
      before = ht.task(old / "tasks" / task)
      check(
        before["link"] == connection and before["profile"]["source"]["extractor"] == config["engines"][name],
        "Old task changed",
      )
      before["primary"], contract = sources[task]
      check(contract == connection["contract"], "Unexpected source")
      label = ht.binding(name, before, entry)
      counts[label] += 1
      if label == "incompatible":
        value["excluded"].append(dict(group=key, task=task))
        continue
      channels = {c: [] for c in ht.CHANNELS}
      for channel, sub in ht.actions(before, archives, session, events):
        row = replay(name, before, entry, sub)
        channels[channel].append(row)
        c = ratios[label + "/" + channel]
        c["turns"] += 1
        c[row["status"]] += 1
        if "new" in row:
          c["submitted"] += 1
          c["at_bound"] += row["new"]["rewards"]["at_bound"]
          counts["changed"] += int(not row["same"])
          counts["restored"] += 1
        else:
          counts["protocol"] += 1
      for channel, rows in channels.items():
        check(1 <= len(rows) <= 3, "Missing trace")
        ratios[label + "/" + channel]["traces"] += 1
        ratios[label + "/" + channel]["with_actions"] += int(any("new" in r for r in rows))
      value["matches"].append(
        dict(
          group=key,
          task=task,
          primary=before["primary"],
          contract=connection["contract"],
          relation=label,
          channels=channels,
        )
      )
  for value in tables.values():
    kinds = {r["relation"] for r in value["matches"]}
    category = next(
      (k for k in ("identical", "same_material", "same_primary", "same_file", "other_material") if k in kinds),
      "no_history",
    )
    counts["targets_" + category] += 1
    counts["with_actions"] += int(
      any("new" in r for match in value["matches"] for v in match["channels"].values() for r in v)
    )
    value["history"] = category
  return dict(counts=dict(counts), channels={k: dict(v) for k, v in ratios.items()}, tasks=tables)


def compare(base, root, stage, release, register, method, prior=None, pilot=False):
  start = monotonic()
  config = ht.sealed(register, method)
  check(config == policy(), "Wrong offline policy")
  record = ht.sealed(base / (stage + ".json"), release)
  check(
    record["phase"] == stage
    and record["method"] == EXPERIMENT
    and record["partial"] == pilot
    and record["scopes"].keys() == config["engines"].keys()
    and (not pilot or stage == "dev"),
    "Wrong edition",
  )
  if stage == "dev":
    check(not prior and not record["previous"], "Wrong starting point")
  else:
    check(prior and record["previous"], "Missing predecessor")
    p = PHASES[PHASES.index(stage) - 1]
    prev = ht.sealed(register.parent / (p + ".json"), prior)
    check(
      prev["release"] == record["previous"] and prev["method"] == method and prev["stage"] == p and not prev["pilot"],
      "Out of order",
    )
  meta = ht.sealed(base / f"collection/{stage}/edition.json", record["edition"])
  check(not meta["product_release"], "Out of scope")
  by_scope = {}
  for name, entry in record["scopes"].items():
    check(config["engines"][name] == entry["engine"], "Unbound scope")
    current = inputs(base, root, name, stage, entry, meta)
    by_scope[name] = replay_scope(root, config, name, current)
    print(name, by_scope[name]["counts"], flush=True)
  check(
    sum(v["counts"]["targets"] for v in by_scope.values()) == record["summary"]["classes"] and config == policy(),
    "Task or engine drift",
  )
  return dict(
    format="texsys.reissue.result/1",
    stage=stage,
    pilot=pilot,
    release=release,
    method=method,
    prior=prior,
    machine_seconds=round(monotonic() - start, 6),
    model_calls=0,
    scopes=by_scope,
  )


if __name__ == "__main__":
  ap = ArgumentParser(description=__doc__)
  ap.add_argument("home", type=Path)
  ap.add_argument("action", choices=["freeze", *PHASES])
  ap.add_argument("--release")
  ap.add_argument("--policy")
  ap.add_argument("--previous")
  ap.add_argument("--artifacts", type=Path, default=ROOT / "build/engineering")
  ap.add_argument("--pilot", action="store_true")
  a = ap.parse_args()
  home = a.home.resolve()
  reg = home / "replay/method.json"
  if a.action == "freeze":
    print(view.dump(reg, policy()))
  else:
    if not (a.release and a.policy):
      ap.error("Expected both release and policy digests")
    body = compare(home, a.artifacts, a.action, a.release, reg, a.policy, a.previous, a.pilot)
    print(view.dump(reg.parent / (a.action + ".json"), body))
