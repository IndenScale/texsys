"""Compact self-contained review records. Integer plans and exact ratios survive browser round trips."""

from base64 import b64encode, b64decode
from zlib import compress, decompress
from pathlib import Path
import sys

import shapely as sh

sys.path.insert(0, str(Path(__file__).resolve().parent))
from instruments import MODELS, evaluate, check, fingerprint, traced, file_sha, ROOT  # noqa:E402
import instruments  # noqa:E402


def closure():
  programs = [Path(__file__), Path(instruments.__file__), Path(instruments.transfer_flow.__file__)]
  return dict(
    format="texsys.action.export/1",
    files={str(f.relative_to(ROOT)): file_sha(f) for f in programs},
    environment=file_sha(ROOT / "tools/environment_factory/collection/uv.lock"),
    evaluators={n: traced.policy(traced.Driver(MODELS[n], [])) for n in ("declared", "paired", "clearance", "joint")},
  )


def zones(faces):
  if faces is None:
    return None
  # Retain all double-precision vertices for measurement, and a derived nanometre view for the browser.
  return dict(
    serial=[b64encode(compress(p.wkb)).decode("ascii") for p in faces],
    path=[[round(x * 1e6), round(y * 1e6)] for x, y in faces[0].exterior.coords],
  )


def geometry(panel):
  if panel is None:
    return None
  polygons = [sh.from_wkb(decompress(b64decode(value, validate=True))) for value in panel["serial"]]
  check(
    len(polygons) == 3
    and all(p.geom_type == "Polygon" and p.is_valid and p.area > 0 and not p.interiors for p in polygons)
    and [[round(x * 1e6), round(y * 1e6)] for x, y in polygons[0].exterior.coords] == panel["path"],
    "Contour divergence",
  )
  return polygons


def display(raw):
  # Decimal merit is derivable and inexact. Preserve its authoritative digest plus the exact fraction.
  source = raw["merit"]
  return dict(
    **{k: v for k, v in raw.items() if k != "merit"},
    merit={
      k: source[k] for k in ("contract", "decision", "digest", "exact_ratio", "gap", "bound", "quality_available")
    },
  )


def alternatives(scope, packet, source):
  options = packet["choices"]
  roles = dict(best="reference", other="alternative")
  forms = {}
  if scope in {"declared", "paired"}:
    roles.update(defect="alias", order="conservation")
  elif scope == "clearance":
    roles.update(defect="stacked", trim="trim_3", turn="conservation")
  else:
    check(scope == "joint", "Unsupported profile")
    roles.update(turn="conservation")
    parents = source["separate"]
    facts = packet["profile"]["recipe"]["observed"]
    i, n, k = parents["central"][2:]
    units = [j for j, row in enumerate(facts["coolers"], 1) if row[:3] == [i, n, k // 2]]
    check(len(units) == 1 and k in (0, 2), "No original selection in operating points")
    for link in (1, 2, 3):
      forms["separate" + str(link)] = dict(plan=[units[0], link, *parents["dualfeed"]])
    p = options["reference"]["plan"].copy()
    # One defined perturbation for the library. Retain the original comparison in all topologies.
    count = max(range(3, 8, 2), key=lambda j: p[j])
    if p[count] > 1:
      p[count] -= 1
    else:
      p[2::2] = [1, 1, 1]
    forms["defect"] = dict(plan=p)
  return roles, forms


def record(scope, history, packet, origin, phase, engine, faces=None):
  check(
    history["admission"] == "pass"
    and packet["name"] == history["task"]
    and history["contract"] == packet["profile"]["digest"]
    and history["observation"] == fingerprint(packet["profile"]["recipe"]["observed"])
    and bool(faces) == (scope == "clearance"),
    "Missing validated source or shape",
  )
  item = dict(
    scope=scope,
    phase=phase,
    source=origin,
    task=packet["name"],
    engine=engine,
    form=history["form"],
    profile=packet["profile"],
    certificate=packet["certificate"],
    outline=zones(faces),
  )
  roles, forms = alternatives(scope, packet, origin)
  check(not forms.keys() & roles.keys(), "Duplicate scenario key")
  entries = {}
  for role, candidate in {**{k: packet["choices"][tag] for k, tag in roles.items()}, **forms}.items():
    event = display(evaluate(scope, item["profile"], item["certificate"], candidate, faces=faces))
    if role in roles:
      tag = roles[role]
      check(
        event["decision"]["digest"] == packet["controls"][tag]["digest"]
        and event["merit"]["digest"] == packet["grades"][tag]["digest"],
        "Earlier control changed",
      )
    entries[role] = event
  check(
    entries["best"]["decision"]["reward"] == entries["other"]["decision"]["reward"] == 1
    and entries["best"]["merit"]["gap"] == 0
    and entries["other"]["merit"]["gap"] > 0,
    "Missing distinct accepted qualities",
  )
  if scope == "joint":
    prior = [int(k[-1]) - 1 for k, v in entries.items() if k.startswith("separate") and v["decision"]["reward"]]
    check(prior == origin["permitted"], "Different prior eligibility")
  else:
    check(entries["defect"]["decision"]["status"] == "fail", "Attack was not caught")
  return dict(item=item, options=entries)


def portable(value):
  if isinstance(value, dict):
    check(all(type(k) is str for k in value), "Non-text key")
    for v in value.values():
      portable(v)
  elif isinstance(value, (list, tuple)):
    for v in value:
      portable(v)
  elif type(value) is int:
    check(abs(value) < 2**53, "Precision loss")
  else:
    check(type(value) in (bool, str, type(None)), "Use exact numbers")


def freeze(entry):
  portable(entry)
  return dict(item=fingerprint(entry["item"]), roles={k: fingerprint(v) for k, v in entry["options"].items()})


def export(document, uid, key):
  one = document["scenarios"][uid]
  return dict(
    format="texsys.action.export/1",
    identity=document["identity"],
    uid=uid,
    role=key,
    item=one["item"],
    result=one["options"][key],
  )
