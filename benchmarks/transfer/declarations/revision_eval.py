"""Check the preserved original, all candidate turns and all packaged controls before recording a new review."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import shutil
import sys

THIS = Path(__file__).resolve().parent
LAB = THIS.parent
HOME = THIS.parents[2] / "tools/environment_factory/merit"
sys.path[:0] = [str(HOME), str(THIS)]
import regrade  # noqa: E402
from regrade import fingerprint, file_sha, check, load, write, trusted  # noqa: E402
from edition import check_one  # noqa: E402
from procurement import expanded  # noqa: E402
from strategies import baseline  # noqa: E402
from enriched import verify_controls, prepare, engine  # noqa: E402
from harbor_pack import inventory  # noqa: E402
from shipment import pack  # noqa: E402
from audit import controls  # noqa: E402

PINS = {
  "dev": "sha256:a785b2f580eb512eceff15601cab7f5eb4dcd1198a79d7f16e5f2d9ba770bda4",
  "reserve": "sha256:2c5289c5348079e9eb18e2d78b3feefaa6df8035fdfefc11fe7f3a3247b1acc4",
}
PAGES = "sha256:311aa8d5fa5581ff79fb8951771389bc88e2e42df29d2c8abda0a1f16608806f"


def check_facts(work, branch, group, root, sources):
  independent = load(work / ("check-" + group + ".json"))
  data = load(root / "report.json")
  subjects = data["subjects"]
  check(not independent["errors"] and independent["snapshot"] == PAGES, "Original reconciliation missing")
  checked = {}
  for key, extra in independent["rows"].items():
    row = sources[key]
    path = work / "indexed" / row["path"]
    code = extra["subject"]
    rec = subjects[code]
    check(row["split"] == branch and file_sha(path) == row["digest"] == rec["source"]["primary"], "Raw drift")
    before = rec["old"]
    eligible = rec["status"] == "pass"
    if before == "pass":
      check(eligible, "Regressed")
    for variant, item in rec["decisions"].items():
      rule = load(root / "parts" / code / (item["tag"] + ".json"))["job"][1]
      if item["cohort"] == "delta":
        f = rule["recipe"]["observed"]
        x = extra["observed"]
        tiers = [[a["count"], a["w"], a["cooling"]] for a in f["racks"]]
        check(
          variant in {"reserve", "procure"}
          and sorted(x["prose"]) == sorted(tiers) == sorted(x["list"])
          and not x["totals"]
          and not x["counts"]
          and x["devices"] == [[v["count"], v["va"]] for v in f["ups"]]
          and sum(n * w for n, w, _ in x["prose"]) == f["total_w"] == sum(n * w for n, w, _ in x["list"]),
          "Independent study differs from re-derived inventory",
        )
    checked[key] = dict(
      project=row["project"],
      source=row["digest"],
      subject=code,
      prior=before,
      eligible=eligible,
      decisions=rec["decisions"],
      unknown=rec["errors"],
    )
  check(
    len(checked) == len(subjects) and set(checked) == {k for k, row in sources.items() if row["split"] == branch},
    "Unaccounted source",
  )
  return checked


def tagged(hard, merit):
  return dict(
    status=hard["status"],
    decision=hard["digest"],
    merit=merit["digest"],
    rewards=merit["rewards"],
    value=merit["value"],
    gap=merit["gap"],
    issue=hard["issue"],
    failed=sorted({row["rule"] for row in hard["checks"] if row["status"] != "pass"}),
  )


def submission(task, profile, cert, entry, source):
  history = []
  chosen = None
  ordinal = entry.get("submission")
  if ordinal is not None:
    check(type(ordinal) is int and 1 <= ordinal <= len(entry["turns"]), "Invalid submission")
  for i, t in enumerate(entry["turns"], 1):
    part = source / task.name / str(i)
    check(t["index"] == i, "Invalid step")
    if t["status"] == "protocol":
      check(not (part / "design.json").exists() and ordinal != i, "Unsubmitted answer")
      history.append(dict(status="protocol", reason=t["error"][:140], finish=t["finish"]))
      continue
    item = load(part / "design.json")
    hard, merit = check_one(profile, cert, item)
    check(
      hard["digest"] == load(part / "checks.json")["digest"]
      and t["candidate"] == hard["candidate"]
      and hard["status"] == t["status"]
      and hard["reward"] == t["reward"],
      "Prior hard judgement drift",
    )
    history.append(dict(**tagged(hard, merit), finish=t["finish"]))
    if ordinal == i:
      chosen = item
  hard, merit = check_one(profile, cert, chosen)
  check(hard["reward"] == entry["reward"], "Lost submission")
  return (
    chosen,
    hard,
    merit,
    dict(
      history=history,
      original_index=ordinal,
      seconds=entry["seconds"],
      prompt_tokens=sum(t["usage"]["prompt_tokens"] for t in entry["turns"]),
      completion_tokens=sum(t["usage"]["completion_tokens"] for t in entry["turns"]),
    ),
  )


def assemble(work, out, group, edition, tag, probes):
  root = trusted(work / ("merit-" + edition), PINS[edition])
  tier = out / "harbor" / group / "primary"
  source = root / tag / "primary"
  previous = source if tag == "delta" else work / group / "release/harbor/primary"
  shutil.copytree(source, tier)
  qa = load(tier / "qa.json")["results"]
  records = {k: {} for k in ("constant", "direct", "program")}
  reports = {k: {} for k in records}
  prior = {}
  meta = {}
  for kind, run in [("direct", "direct"), ("program", "code")]:
    base = work / "agent" / (group + "-" + run)
    _, model, _ = controls(previous, base)
    check(
      (model["max_tokens"], model["temperature"], model["max_turns"], model["model"])
      == (3072, 0, 3, "Qwen4-35B-A3B-oQ8e"),
      "Changed inference conditions",
    )
    prior[kind] = (base, {r["task"]: r for r in model["results"]})
    meta[kind] = dict(trace=file_sha(base / "run.json"), source=model["manifest"], model=model["model"])
  meta["constant"] = dict(method=file_sha(THIS / "strategies.py"), extension=file_sha(Path(__file__)))
  actions = {}
  for key, case in sorted(qa.items()):
    task = tier / "tasks" / key
    old = previous / "tasks" / key
    check(
      inventory(task / "environment") == inventory(old / "environment")
      and file_sha(task / "instruction.md") == file_sha(old / "instruction.md"),
      "Changed public interface",
    )
    (raw,) = list((root / "parts").glob("*/" + key + ".json"))
    bundle = load(raw)
    profile = load(task / "tests/contract.json")
    cert = load(task / "tests/certificate.json")
    check(
      profile == bundle["job"][1]
      and cert == bundle["certificate"]
      and profile == load(task / "environment/public/contract.json")
      and case["controls"].keys() == bundle["choices"].keys(),
      "Task binding drift",
    )
    details = {}
    for control, candidate in bundle["choices"].items():
      decision, proof = check_one(profile, cert, candidate)
      check(
        decision["digest"] == case["controls"][control]["digest"] and proof == bundle["decisions"][control],
        "Unexpected judgement",
      )
      facts = tagged(decision, proof)
      if control in ("reference", "absent"):
        details["oracle" if control == "reference" else "nop"] = facts
      for public in (True, False):
        probes.append((task, public, control, dict(facts, candidate=candidate)))
    r = profile["recipe"]
    direct = baseline(expanded(r) if r["family"] == "procure" else r)
    for kind in records:
      if kind == "constant":
        candidate = direct
        hard, merit = check_one(profile, cert, candidate)
        trace = {}
      else:
        base, src = prior[kind]
        candidate, hard, merit, trace = submission(task, profile, cert, src[key], base)
      details[kind] = dict(**tagged(hard, merit), **trace)
      reports[kind][key] = hard
      records[kind][key] = candidate
      probes.append((task, False, kind, dict(details[kind], candidate=candidate)))
    actions[key] = details
  replays = {
    kind: prepare(out / "trials" / group / kind / "trace", tier, kind, records[kind], reports[kind], meta[kind])
    for kind in records
  }
  return dict(dataset=fingerprint(inventory(tier)), replays=replays, actions=actions, parents=meta)


def main(work, out):
  check(not out.exists() and file_sha(work / "indexed/snapshot.json") == PAGES, "Need unused directory and pinned data")
  sources = load(work / "indexed/snapshot.json")["records"]
  checked = {}
  for split, group in [("dev", "dev"), ("reserve", "first")]:
    root = trusted(work / ("merit-" + split), PINS[split])
    checked.update(check_facts(work, split, group, root, sources))
  probes = []
  groups = {}
  for group, split, tag in [
    ("dev", "dev", "retained"),
    ("first", "reserve", "retained"),
    ("delta", "reserve", "delta"),
  ]:
    groups[group] = assemble(work, out, group, split, tag, probes)
    items = list(groups[group]["actions"].values())
    print(
      group,
      len(items),
      [
        (k, sum(a[k]["rewards"]["reward"] for a in items), sum(a[k]["rewards"]["at_bound"] for a in items))
        for k in items[0]
      ],
      flush=True,
    )
  print("standalone", len(probes), flush=True)
  standalone = verify_controls(probes)
  for split in PINS:
    trusted(work / ("merit-" + split), PINS[split])
  total = Counter()
  for key, row in checked.items():
    for decision in row["decisions"].values():
      total[decision["identity"]] += 1
  stored = pack(out / "harbor", out / "texsys-harbor-v9q.tar.gz")
  original = pack(work / "agent", out / "transfer9q-model.tar.gz")
  report = dict(
    format="texsys.declarations.review/1",
    original=PINS,
    program=file_sha(Path(__file__)),
    adapter=file_sha(THIS / "revision_model.py"),
    engine=engine(),
    version=fingerprint(regrade.freeze()),
    standalone=standalone,
    groups=groups,
    raw=checked,
    summary=dict(
      pages=len(checked),
      projects=len({r["project"] for r in checked.values()}),
      before=len({r["project"] for r in checked.values() if r["prior"] == "pass"}),
      eligible=len({r["project"] for r in checked.values() if r["eligible"]}),
      independent=len(total),
      instances=sum(total.values()),
    ),
    delivery=stored,
    traces=original,
  )
  write(out / "campaign.json", report)
  print(standalone, report["summary"], file_sha(out / "campaign.json"))


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("work", type=Path)
  cli.add_argument("out", type=Path)
  args = cli.parse_args()
  main(args.work.resolve(), args.out.resolve())
