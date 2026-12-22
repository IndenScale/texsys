"""Add a quality channel with a checked bound, keeping the answer format and the hard constraints intact."""

from __future__ import annotations
from copy import deepcopy
from pathlib import Path
import shutil
from collections import Counter

from binding import HOME, fingerprint
from assessment import evaluate as standard
from comparison import frontier
from controls import proof, worsen, check
from intake import encode
from questions import public
from shipping import DatasetManifest, DatasetTaskRef, Packager, Task, put, copy, inventory, task_config, exercise, TEXT
import patterns
import procurement
from restock import purchases, price
from quality_grade import LIBRARY, package_seal, sign, decision

HERE = Path(__file__).resolve().parent
TRANSPORT = {key: (HOME if key == "comparison.py" else HERE) / key for key in LIBRARY}

PROCURE = """Design two independent full-load, whole-rack paths with limited inventory expansion.
The original list in observed.ups is the available equipment. You may procure up to
study.each_spare_limit extra UPS units of EACH distinct listed VA rating.
Expand the original UPS entries in the listed order, repeating by count.
Append the optional slots in order of increasing VA, study.each_spare_limit slots per size.
There must be one plan row per original device and per optional slot. An all-zero optional
row costs nothing. Otherwise you must purchase the whole unit at its full listed VA.
Each row contains a block of counts per rack type on path A, followed by path B in the same
observed.racks order. Use nonnegative integers only. At least one entire block in every row
must be zero. Racks in each tier are interchangeable. Each path on its own must serve exactly
the full given count of each rack type after complete loss of the other path.
At full simultaneous nameplate power a single device may handle no more than
va*study.rating_ratio_pct/100 watts and no more than va VA at PF study.load_pf_pct/100.
Meet both limits before minimizing the sum of the VA ratings bought.
This study assumes independent paths and full transfers. No claim is made about transients
or actual site availability."""


def certify(profile, method, lower, witness):
  return sign(profile, method, lower, witness, package_seal(TRANSPORT))


def judge(profile, design):
  apply = procurement.evaluate if profile["variant"] == "procure" else standard
  return apply(profile, encode(design) if design is not None else b"")


def check_one(profile, cert, design):
  hard = judge(profile, design)
  expected = price(profile["recipe"], design)
  check((expected is not None) == bool(hard["reward"]), "independent status disagreement")
  if expected is not None:
    check(expected == hard["quality"]["value"], "independent objective difference")
  else:
    check(hard["quality"] is None, "unqualified score")
  return hard, decision(profile, cert, hard, TRANSPORT)


def alternative(recipe, reference):
  for plan in worsen(recipe, reference):
    return plan
  n = len(recipe["observed"]["racks"])
  return [v[n:] + v[:n] for v in reference]


def design(original, recipe, source):
  old = original[3]["plan"] if original else None
  if recipe["family"] == "recovery":
    profile = original[1]
    witness = proof(recipe)
    best = min(frontier(recipe), key=lambda p: p[1])
    proposal = [best[0]]
    alternate = next([x] for x, v in frontier(recipe) if v != best[1])
    certificate = certify(profile, "complete_enumeration", best[1], dict(key=witness["key"]))
    return (
      profile,
      proposal,
      alternate,
      certificate,
      dict(primary="pass", definition="declared", choices=witness["valid"]),
    )
  result = patterns.tight(recipe, old)
  info = dict(
    primary=result["status"],
    definition="declared" if old else "two_itemizations",
    method="configuration search",
    trace=result["found"],
  )
  if result["status"] == "pass":
    from assessment import bind

    profile = original[1] if old else bind(recipe, source)
    cert = certify(profile, "integer_stock", result["lower"], dict(base=result["base"], cut=result["certificate"]))
    other = old if old and old != result["plan"] else alternative(recipe, result["plan"])
    return profile, result["plan"], other, cert, info
  if result["status"] == "indeterminate":
    return None, None, None, None, info
  info["shortage"] = result["certificate"]
  refill = purchases(recipe, result["certificate"])
  info["procurement"] = refill["status"]
  if refill["status"] != "pass":
    return None, None, None, None, info
  info["procurement_search"] = refill["trace"]
  info["options"] = procurement.incremental(refill["recipe"])
  profile = procurement.bind(refill["recipe"], source)
  cert = certify(profile, "stock_deficit", refill["lower"], dict(cut=info["shortage"]))
  return profile, refill["plan"], refill["alternative"], cert, info


def evaluate_controls(profile, cert, choices):
  expected = {
    "reference": "pass",
    "alternative": "pass",
    "invalid": "error",
    "initial": "fail",
    "absent": "indeterminate",
    "forged": "fail",
    "forged_objective": "fail",
    "boolean": "fail",
    "missing": "indeterminate",
    "negative": "fail",
    "compound": "fail",
  }
  qa = {}
  reports = {}
  for name, item in choices.items():
    hard, merit = check_one(profile, cert, item)
    check(hard["status"] == expected.get(name, hard["status"]), name + " control mismatch")
    if not hard["reward"]:
      check(
        merit["rewards"] == dict(reward=0, efficiency=0, at_bound=0) and not merit["quality_available"],
        "Ineligible score",
      )
    qa[name] = {k: hard[k] for k in ("digest", "candidate", "status", "metrics", "reward")}
    reports[name] = merit
  return qa, reports


def make(code, recipe, source, original=None):
  profile, plan, other, certificate, info = design(original, recipe, source)
  if not profile:
    return info, None
  family = profile["variant"]
  if original:
    check(profile["recipe"] == recipe and profile["source"] == source, "changed original")
    name, _, record, _, _ = original
  else:
    name = code.lower() + "-" + family
    initial = dict(plan=[[0] * len(x) for x in plan])
    record = public(profile, initial, "Capacity study " + code, code)
  answer = dict(plan=plan)
  backup = dict(plan=other)
  boolean = deepcopy(answer)
  boolean["plan"][0][0] = True
  negative = deepcopy(answer)
  negative["plan"][0][0] = -1
  choices = dict(
    reference=answer,
    alternative=backup,
    initial=record["initial"],
    invalid=[],
    absent=None,
    forged=dict(answer, status="pass"),
    forged_objective=dict(answer, reward=1, efficiency=1),
    boolean=boolean,
    negative=negative,
    missing={},
    compound=dict(negative, approved=True),
  )
  if original:
    choices["previous"] = original[3]
  if family == "procure":
    # Erase every newly purchased unit without changing any nameplate demands.
    offset = sum(a["count"] for a in recipe["observed"]["ups"])
    choices["erase_purchase"] = dict(plan=plan[:offset] + [[0] * len(x) for x in plan[offset:]])
    check(not judge(profile, choices["erase_purchase"])["reward"], "Unpaid augmentation")
  qa, validation = evaluate_controls(profile, certificate, choices)
  first = validation["reference"]
  check(first["value"] <= validation["alternative"]["value"] and plan != other, "reference control")
  if original:
    check(
      validation["previous"]["rewards"]["reward"] == 1
      and validation["previous"]["decision"] == original[4]["reference"]["digest"],
      "altered first decision",
    )
    check(original[4]["initial"]["digest"] == qa["initial"]["digest"], "changed starting condition")
  info.update(
    value=first["value"],
    lower=certificate["lower"],
    attained=bool(first["rewards"]["at_bound"]),
    alternative=validation["alternative"]["value"],
    prior=validation.get("previous", {}).get("value"),
    checks=dict(Counter(v["status"] for v in qa.values())),
    family=family,
    tag=name,
    contract=profile["digest"],
  )
  eq = (
    proof(recipe)
    if family != "procure"
    else dict(
      key=fingerprint(dict(before=proof(recipe)["key"], assortment=profile["recipe"]["study"]["each_spare_limit"]))
    )
  )
  info["identity"] = eq["key"]
  return info, dict(
    job=[name, profile, record, answer, qa], choices=choices, decisions=validation, certificate=certificate
  )


def issue(base, materials, previous):
  job = materials["job"]
  name, profile, record, answer, cases = job
  old = previous / "tasks" / name if previous else None
  if old and old.is_dir():
    check(load_equal(old / "tests/contract.json", profile), "old profile drift")
    shutil.copytree(old, base)
    put(base / "solution/design.json", answer)
  else:
    if "procure" in TEXT:
      raise ValueError("Unexpected prompt collision")
    TEXT["procure"] = PROCURE
    try:
      exercise(base, job)
    finally:
      TEXT.pop("procure")
    if record["kind"] == "procure":
      public_dir = base / "environment/public"
      for dep in ("procurement.py", "graded_cli.py"):
        copy(TRANSPORT[dep], public_dir / dep)
      put(public_dir / "score.py", "from graded_cli import main\nmain(False)")
  folder = base / "tests"
  for key, dep in TRANSPORT.items():
    copy(dep, folder / key)
  put(folder / "score.py", "from graded_cli import main\nmain(True)")
  put(folder / "certificate.json", materials["certificate"])
  image = "localhost/texsys/transfer:" + fingerprint(inventory(base / "environment"))[7:31]
  put(
    base / "task.toml",
    task_config(dict(record, name=name), image).replace(
      'version = "1.0.0"', f'version = "9.2.0-{profile["digest"][7:23]}"'
    ),
  )
  if old and old.is_dir():
    check(
      inventory(old / "environment") == inventory(base / "environment")
      and (old / "instruction.md").read_bytes() == (base / "instruction.md").read_bytes(),
      "Changed public inputs",
    )
  task = Task(base)
  check(
    task.config.environment.network_mode.value == "no-network"
    and task.config.verifier.environment_mode.value == "separate",
    "Missing isolation",
  )
  return DatasetTaskRef(name=task.name, digest="sha256:" + Packager.compute_content_hash(base)[0]), dict(
    contract=profile["digest"], controls=cases, image=image
  )


def load_equal(path, doc):
  from texsys.strict_json import load

  return fingerprint(load(path)) == fingerprint(doc)


def emit(target, cases, pin, previous=None):
  if not cases:
    return None
  data = DatasetManifest(
    dataset=dict(
      name="texsys/capacity-efficiency",
      version="9.2.0-" + pin[7:23],
      description="Separate feasibility, resource efficiency and bound attainment",
    )
  )
  qa = {}
  for tag, material in sorted(cases.items()):
    ref, state = issue(target / "tasks" / tag, material, previous)
    data.tasks.append(ref)
    qa[tag] = state
  put(target / "dataset.toml", data.to_toml())
  put(target / "qa.json", dict(receipt=pin, results=qa))
  return fingerprint(inventory(target.parent))
