"""Project registered catalogue observations, choices and evaluator outputs into the offline review room."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
import csv
import io
import json
from pathlib import Path
import sys
import yaml

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[2] / "benchmarks/transfer"
sys.path[:0] = [str(LAB / "interchange"), str(LAB / "reporting")]
import replay  # noqa:E402
from replay import x, check, read  # noqa:E402
import catalogues  # noqa:E402
import trials  # noqa:E402


def label(path, kind, valid):
  fallback = path.name
  if not valid:
    return None
  raw = path.read_bytes().decode("utf-8-sig")
  if kind in ("device", "rack"):
    values = yaml.load(raw, Loader=yaml.CSafeLoader)
    fields = [values.get("manufacturer"), values.get("model")]
    return " ".join(str(v) for v in fields if v is not None and type(v) in (str, int, float)) or None
  table = list(csv.DictReader(io.StringIO(raw, newline="")))
  if len(table) != 1:
    return None
  item = table[0]
  return item.get("Name") or item.get("name") or item.get("id") or fallback


def variants(packet, record, fixed):
  choices = packet["choices"]
  for name in ("reference", "alternative", "initial"):
    yield name, choices[name], packet["controls"][name]["digest"]
  yield "uniform", fixed, None
  for name, test in record["attacks"].items():
    if test:
      yield name, {"plan": test["plan"]}, test["hard"]


def assignment(recipe, plan, checks):
  data = recipe["observed"]
  terms = recipe["study"]["terms"]
  rows = {r["id"]: r for r in checks}
  if recipe["family"] == "directbanks":
    buses = []
    for i, key in enumerate(("A", "B")):
      entry = x.study.proof.addresses(i).get(tuple(plan[i * 3 : i * 3 + 3]))
      labels = [rows[k + "/" + key]["status"] for k in ("address", "restricted", "window")]
      check((entry is not None) == all(s == "pass" for s in labels), "Unexplained bus verdict")
      n = sum(count * 8 * j for j, count in enumerate(plan[i * 3 : i * 3 + 3], 1))
      check(rows["local/" + key]["value"] == n, "Lost channel")
      if entry:
        check(entry["cycles"] == rows["window/" + key]["value"] and entry["capacity"] == n, "Wrong address timing")
      buses.append(entry)
    return dict(buses=buses)
  racks = []
  unit = data["device"]
  chassis = data["rack"]
  for i, position in enumerate(terms["positions"]):
    a, b = plan[i], plan[i + 3]
    top = 2 * terms["top_u"][i]
    rear = 2 * terms["rear_u"][i]
    fixed = chassis["tare_g"] + terms["fixed_g"]
    size = unit["parts_half_u"]
    height = 2 * chassis["height_u"]
    used = (a + b) * size + top + rear * int(unit["through"])
    mass = fixed + (a + b) * unit["gross_g"]
    check(
      rows["space/" + position]["value"] == used
      and rows["space/" + position]["maximum"] == height
      and rows["rating/" + position]["value"] == rows["position/" + position]["value"] == mass,
      "Rack projection differs from judge",
    )
    racks.append(
      dict(
        name=position,
        tare=fixed,
        after_first=fixed + a * unit["gross_g"],
        after_second=mass,
        height=height,
        top=top,
        rear=rear,
        first=a,
        added=b,
        size=size,
        headroom=height - used,
        weight_left=min(chassis["limit_g"], terms["site_limit_g"][i]) - mass,
      )
    )
  return dict(racks=racks)


def examine(driver, packet, attacks, fixed, material):
  result = {}
  spec = packet["profile"]["recipe"]
  check(attacks["contract"] == packet["profile"]["digest"], "Wrong case basis")
  for key, candidate, expected in variants(packet, attacks, fixed):
    hard, merit = driver.judge(packet["profile"], packet["certificate"], candidate)
    check((not expected or expected == hard["digest"]) and hard["product_release"] is False, "Different evaluation")
    plan = candidate["plan"]
    projected = assignment(spec, plan, hard["checks"])
    record = dict(
      plan=plan,
      status=hard["status"],
      checks=hard["checks"],
      quality=hard["quality"],
      rewards=merit["rewards"],
      candidate=hard["candidate"],
      **projected,
    )
    check((record["status"] == "pass") == all(r["status"] == "pass" for r in record["checks"]), "Lost a failure")
    stamp = x.fingerprint(record)
    check(material.setdefault(stamp, record) == record, "Output collision")
    result[key] = dict(view=stamp, decision=hard["digest"], merit=merit["digest"])
  return result


def scope(family, collection, profile, spec):
  index = x.fingerprint(spec["study"]["form"])
  shared = dict(
    form=spec["study"]["form"],
    terms=spec["study"]["terms"],
    runtime=profile["runtime"],
    variant=profile["variant"],
    format=profile["format"],
    budget=profile["budget"],
    id=index,
  )
  check(collection.setdefault(family, shared) == shared, "Unregistered variant")
  return dict(
    parameters=spec["study"]["parameters"],
    field=spec["field"],
    observation=spec["observed"],
    contract=profile["digest"],
    source=profile["source"],
  )


def derive(home):
  evidence = trials.Evidence()
  report = catalogues.report(evidence)
  plan = x.confirmed(home, replay.POLICY)
  pool = read(home / "index.json")
  uniform = read(home / "blind.json")
  check(x.file_sha(home / "blind.json") == catalogues.BLIND, "Unknown blind study")
  x.roster.verify(home, x.PIN["index.json"])
  scope_table = {}
  media = {}
  models = {}
  groups = {}
  candidates = {}
  unique = {}
  subjects = {}
  references = read(home / "fixtures-pilot.json")["fixtures"]
  for phase in x.STAGES:
    group_path = home / ("group-" + phase + ".json")
    group = read(group_path)
    check(x.file_sha(group_path) == replay.TRIALS[phase + "/directbanks"][0], "Group drift")
    stamp = group["replays"]["run-" + phase]["pin"]
    run = x.checked(home, phase, stamp)
    a_path = home / ("audit-" + phase + ".json")
    attacks = read(a_path)
    check(x.file_sha(a_path) == "sha256:" + catalogues.EXTRA[phase][1], "Different red team")
    readers = read(run / "readings.json")
    links = read(run / "links.json")
    locations = {Path(v["path"]).parts[1]: key for key, v in links.items() if Path(v["path"]).name.startswith("f000.")}
    check(group["members"].keys() == locations.keys(), "Lost a source")
    engines = x.factory.modules()
    for uid, row in group["members"].items():
      item = pool["entries"][uid]
      source = item["source"]
      doc = next(k for k in item["files"] if k.startswith("f000."))
      path = home / "originals" / item["batch"] / uid / doc
      obs = readers[locations[uid]]
      check(
        x.file_sha(path) == item["files"][doc]["sha"] == obs["source"] and row["facts"] == obs["facts"],
        "Original changed",
      )
      title = label(path, row["kind"], row["read"]) or Path(source["member"]).stem
      d = row["decision"]
      summary = dict(
        id=uid,
        phase=phase,
        unit=row["kind"],
        label=title,
        path=source["member"],
        raw=obs["source"],
        library=source["archive"],
        lines=source.get("lines"),
        status=d["status"],
        issue=d.get("issue"),
        prior=row["old"],
        decoded=row["read"],
        projected=row["projected"],
        entity=row["entity"],
      )
      subjects[uid] = summary
      for name, anchor in references.items():
        if obs["source"] == anchor["source"] and phase == "dev":
          models[name] = uid
      if d["status"] != "pass":
        continue
      family = d["project"]
      packet = read(run / "products" / family / "release/parts" / d["source"] / "packet.json")
      profile = packet["profile"]
      spec = profile["recipe"]
      check(
        packet["name"] == d["task"] and profile["digest"] == d["contract"] and spec["family"] == family,
        "Unrelated exercise",
      )
      check(profile["source"]["seal"] == "sha256:" + d["material"], "Material drift")
      control = uniform["report"][family]["decisions"]["frequency_support"]
      findings = attacks["parts"][family]["results"][d["source"]]
      views = examine(engines[family], packet, findings, control, media)
      certificate = packet["certificate"]
      form = d["form"]
      check(
        form == findings["form"] == x.fingerprint([family, certificate["proof"]["classes"]]), "Different design class"
      )
      if form not in unique:
        unique[form] = phase
      groups.setdefault(form, []).append(uid)
      summary.update(family=family, form=form, task=d["task"])
      candidates[uid] = dict(
        **scope(family, scope_table, profile, spec), views=views, origin=obs, certificate=certificate
      )
    check(x.checked(home, phase, stamp) == run, "Group moved")
    print(phase, len(subjects), len(candidates), len(media), flush=True)
  check(models.keys() == references.keys(), "Lost reference")
  roots = {v["archive"] for v in (e["source"] for e in pool["entries"].values())}
  archives = pool["support"]["config"]["archives"]
  check(
    len(candidates) == sum(r["tasks"] for r in report["totals"].values())
    and len(groups) == sum(report["forms"].values()),
    "Incorrect number of projections",
  )
  counts = dict(
    raw=len(subjects),
    executable=len(candidates),
    classes=len(groups),
    view_records=len(media),
    outcomes=dict(Counter(v["status"] for v in subjects.values())),
    decisions=sum(len(o["views"]) for o in candidates.values()),
  )
  return dict(
    format="texsys.interchange.review/1",
    program=x.file_sha(Path(__file__)),
    policy=replay.POLICY,
    engine=plan["engine"],
    blind=catalogues.BLIND,
    scopes=scope_table,
    subjects=subjects,
    media=media,
    exercises=candidates,
    representatives=groups,
    first_seen=unique,
    models=models,
    libraries={
      k: dict(repository=archives[k]["repository"], revision=archives[k]["revision"], digest=archives[k]["digest"])
      for k in roots
    },
    counts=counts,
  )


def main(home, target):
  data = derive(home)
  result = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode() + b"\n"
  target.mkdir(exist_ok=True, parents=True)
  file = target / "designs.json"
  if not file.exists():
    with file.open("xb") as f:
      f.write(result)
  check(file.read_bytes() == result, "Changed projection")
  receipt = dict(
    format=data["format"],
    policy=data["policy"],
    program=data["program"],
    counts=data["counts"],
    digest=x.file_sha(file),
  )
  print(x.roster.compact(target / "designs.receipt.json", receipt), receipt, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("out", type=Path)
  args = p.parse_args()
  main(args.home.resolve(), args.out.resolve())
