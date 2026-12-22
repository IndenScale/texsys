"""Join independently verified loads only through a common physical observation."""

from __future__ import annotations
from fractions import Fraction as F
from pathlib import Path
from math import ceil
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / name) for name in ("observations", "plant", "scoped")]
import route_claims as routing  # noqa:E402
import cluster  # noqa:E402
from cluster import check, fingerprint, traced  # noqa:E402

POWER = routing.electrical
HEAT = routing.cooling
BOTH = routing.STUDIES


def joined(p, c):
  for name, v in BOTH.items():
    item = p if name == "dualfeed" else c
    check(
      item.keys() == {"version", "family", "scope", "source", "trace", "extractor", "facts"}
      and item["version"] == traced.VERSION
      and item["family"] == v.SCOPE["family"]
      and item["scope"] == name + "/" + item["trace"],
      "Unconfirmed scope",
    )
    for k in ("source", "trace", "extractor"):
      code = item[k]
      check(
        isinstance(code, str)
        and len(code) == 71
        and code.startswith("sha256:")
        and all(a in "0123456789abcdef" for a in code[7:]),
        "Invalid identity",
      )
  check(all(p[k] == c[k] for k in ("source", "trace", "extractor")), "Different scope or source")
  f = p["facts"]
  check(
    f["kind"] == "facility" and fingerprint(routing.bind("central", f)) == fingerprint(c["facts"]),
    "Heat and power have different duties",
  )
  return dict(load=f, source=p["source"], locator=p["trace"], reader=p["extractor"])


def inputs(load):
  check(load["kind"] == "facility", "Facility required")
  p = POWER.recipe(load)
  c = HEAT.recipe(routing.bind("central", load))
  check((load["stress_w"] + 999) // 1000 == c["observed"]["design_kw"][1], "Wrong upper conversion")
  return p, c


def pump(rule, plan):
  m, n = plan[2:4]
  water = rule["study"]["options"][m - 1][1]
  terms = rule["study"]["terms"]
  power = HEAT.kernel.pump(water, terms["pump_dp_pa"][0], terms)
  # Recompute with mass in kg/s, differential pressure in Pa, efficiency as a ratio.
  check(power == ceil(F(water, 1000) * 160000 / 980 / F(7, 10)) and power > 0, "Pump unit drift")
  return n * power


def reopen(home, group, study):
  blobs = {}
  for key in group["entries"]:
    f = home / "materials" / fingerprint(key)[7:39]
    check(not f.is_symlink() and f.is_file() and 0 < f.stat().st_size <= 2**20, "Missing sealed input")
    blobs[key] = f.read_bytes()
  check(bool(group["release"]) == bool(blobs) and (not blobs or (home / "batch").is_dir()), "Missing signed batch")
  g = cluster.Group(study, blobs, home, group["engine"])
  root = g.restored(group)
  return {k: traced.loads(b.decode()) for k, b in blobs.items()}, root


def confirm(root, item, entry, model):
  packet = cluster.read(root / "parts" / entry["subject"] / "packet.json")
  profile = packet["profile"]
  check(
    packet["name"] == entry["task"]
    and entry["contract"] == profile["digest"]
    and profile["recipe"] == model.recipe(item["facts"])
    and profile["source"]["seal"] == fingerprint(item),
    "Contract changed",
  )
  candidate = packet["choices"]["reference"]
  audit = traced.lib.qualified.judge(profile, model.kernel, traced.lib.encode(candidate))
  cert = packet["certificate"]
  check(
    audit["status"] == "pass"
    and audit["product_release"] is False
    and audit["quality"]["value"] == entry["metrics"]["value"] == model.proof.prove(profile["recipe"], cert["proof"])
    and candidate == dict(plan=entry["metrics"]["plan"]),
    "Prior witness changed",
  )
  return dict(
    plan=candidate["plan"],
    value=audit["quality"]["value"],
    contract=profile["digest"],
    material=profile["source"]["seal"],
    task=entry["task"],
  )
