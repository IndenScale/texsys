"""Produce scoped inputs and their witnesses. Cross-source joins are always constrained by the original group."""

from collections import defaultdict
from file_policy import ROUTES, MODELS, check, fingerprint, key_sites, joint, power, traced
import observation_bank as bank


def observations(home, spec, summary):
  check(set(spec["read"]) <= ROUTES["dispatch"].keys(), "Unregistered reader")
  return {
    role: {key: bank.opened(home, role, key, summary["identity"], summary["entries"][role][key]) for key in records}
    for role, records in spec["read"].items()
  }


def viable_bank(m):
  # Wiring mode is essential for physical correspondence. Do not use the minimum matrix
  # extent as a substitute, or let a missing pin participate in a correspondence.
  pins = m["matrix_pins"]
  if pins.get("direct"):
    return True  # handed.one_per_pin checks all active direct points and uniqueness for the selected hand.
  rows, cols = pins.get("rows"), pins.get("cols")
  if not (rows and cols):
    return False
  vals = rows + cols
  return all(type(p) is str and p.strip() == p and p not in ("", "NO_PIN") for p in vals) and len(set(vals)) == len(
    vals
  )


def register(key, doc, contacts, errors, veto, pin):
  meta = doc["meta"]
  why = veto or (None if doc["pairing"] and viable_bank(meta) else "unverified_pin_banks")
  result = key_sites.collect(meta, {} if why else contacts, errors)
  info = dict(
    extent=doc["extent"],
    wiring=doc["wiring"],
    split=meta["split"]["enabled"],
    variants=doc["variant_count"],
    status=result["issues"],
    skipped=result["skipped"],
    pairs=result["paired"],
    judgments={},
  )
  if why:
    info["status"]["paired"] = why
  common = dict(source=key, extent=doc["extent"], layouts=fingerprint(meta["layouts"]))
  slots = []
  if result["declared"] is not None:
    slots.append(("declared", "all", result["declared"], common))
  if result["paired"]:
    check(not errors and not why, "Unresolved ambiguous contact")
    for row in result["paired"]["items"]:
      chosen = row["source"]
      witness = dict(**common, selected=chosen, candidates=fingerprint(contacts), evidence=fingerprint(row))
      slots.append(("paired", row["role"], row["facts"], witness))
  for name, role, facts, witness in slots:
    label = fingerprint([key, role, witness])
    item = traced.material(MODELS[name].SCOPE["family"], key, name + "_" + role, facts, pin, witness)
    check(role not in info["judgments"], "Duplicate keyboard role")
    info["judgments"][role] = dict(scope=name, key=label)
    yield name, label, item
  return info


def publication(key, document, sensor, method):
  row = dict(source=key, **document)
  name = "P" + key[7:]
  facts = {}
  denied = []
  for domain in ("site", "equipment"):
    terms = dict(group=domain, canonical=name, source=key)
    jobs, used, skip = power.route(name, terms, row, sensor, method)
    check(not used.keys() & facts.keys(), "Same designation used in incompatible domains")
    facts.update(used)
    denied.extend(skip)
    for n, d in jobs.items():
      for tag, item in d.items():
        yield n, tag, item
  return dict(claims=facts, withheld=denied)


def project(spec, observed, policy, identity):
  read = {role: {key: r for key, r in rows.items() if r["status"] == "pass"} for role, rows in observed.items()}
  notes = {}
  issues = [x for x in spec["held"].values()]
  warnings = []
  for role, rows in observed.items():
    for key, row in rows.items():
      if row["status"] != "pass":
        (warnings if row["status"] == "error" else issues).append(role + "/" + row["reason"])
  for key, doc in read.get("schedule", {}).items():
    details = yield from publication(key, doc, identity, policy["claims"])
    notes[key] = details
    issues.extend("schedule/" + v["reason"] for v in details["withheld"])
  for key, doc in read.get("outline", {}).items():
    witness = {k: v for k, v in doc.items() if k not in {"status", "facts"}}
    notes[key] = dict(
      rings=doc["rings"], layers=doc["layers"], warning=doc["warning"], verified=fingerprint(doc["verification"])
    )
    yield (
      "clearance",
      key,
      traced.material(MODELS["clearance"].SCOPE["family"], key, "clearance", doc["facts"], identity, witness),
    )
  contacts = {k: v["contact"] for k, v in read.get("terminals", {}).items()}
  errors = [k for k, v in observed.get("terminals", {}).items() if v["status"] == "error"]
  for key, doc in read.get("keyboard", {}).items():
    info = yield from register(key, doc, contacts, errors, spec["pairing_block"], identity)
    notes[key] = info
    issues.extend(k + "/" + s for k, s in info["status"].items())
  return dict(observed=any(read.values()), details=notes, issues=sorted(set(issues)), errors=sorted(set(warnings)))


def assemble(spec, folder, summary, policy):
  items = {k: {} for k in MODELS}
  membership = {k: defaultdict(list) for k in MODELS}
  notes = {}
  for g, s in sorted(spec["groups"].items()):
    observed = observations(folder, s, summary)
    scoped = {n for role in observed for n in ROUTES["dispatch"][role]}
    feed = project(s, observed, policy, summary["identity"])
    while True:
      try:
        n, key, item = next(feed)
      except StopIteration as end:
        notes[g] = end.value
        break
      check(
        n in scoped and items[n].setdefault(key, item) == item and g not in membership[n][key],
        "Alias collision or missing scope",
      )
      membership[n][key].append(g)
  return items, membership, notes


def composite(items, membership, stamps, dest, method):
  op = joint.operating.op
  check(
    ROUTES["requires"] == {"joint": list(op.BOTH)} and items["central"].keys() <= items["dualfeed"].keys(),
    "Unexpected component relationship",
  )
  report = {}
  for key in sorted(items["central"]):
    sources = membership["central"][key]
    check(sources == membership["dualfeed"][key], "Sources differ across services")
    observations = {k: traced.loads(items[k][key].decode()) for k in op.BOTH}
    binding = op.joined(observations["dualfeed"], observations["central"])
    entries = {n: stamps[n]["entries"][key] for n in op.BOTH}
    blocked = [n for n, row in entries.items() if row["admission"] != "pass"]
    record = dict(sources=sources, binding=binding, blocked=blocked)
    if not blocked:
      parts = {n: op.confirm(dest / n / "batch/release", observations[n], entries[n], m) for n, m in op.BOTH.items()}
      items["joint"][key] = joint.create(binding, parts, method)
      membership["joint"][key] = sources
      record.update(parents={n: t["contract"] for n, t in parts.items()})
    report[key] = record
  return report
