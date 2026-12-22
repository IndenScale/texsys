"""Issuer shared by repository replay and unlabelled raw directories."""

from __future__ import annotations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import coupled_study as study  # noqa:E402
from coupled_study import operating, check, traced, fingerprint  # noqa:E402
from cluster import Group, file_sha  # noqa:E402


def engine():
  return dict(
    issuer=file_sha(Path(__file__)),
    engine=traced.policy(traced.Driver(study, [])),
    components={k: traced.policy(traced.Driver(v, [])) for k, v in operating.op.BOTH.items()},
  )


def create(binding, parents, version):
  check(
    binding.keys() == {"source", "locator", "reader", "load"}
    and parents.keys() == {"dualfeed", "central"}
    and version["engine"] == traced.policy(traced.Driver(study, [])),
    "Unbound service",
  )
  f = operating.compose(binding["load"])
  for k, model in operating.op.BOTH.items():
    record = parents[k]
    check(
      record["contract"] and record["material"] and record["task"] and record["value"] > 0, "Missing approved parent"
    )
    rule = model.recipe(operating.op.routing.bind(k, binding["load"]))
    cost = model.proof.calculate(rule, dict(plan=record["plan"]))
    check(record["value"] == cost, "Changed equipment choice")
  check(
    f["reference"] == [parents["dualfeed"]["value"] // 1000, parents["central"]["value"]], "Independent scales changed"
  )
  trace = dict(
    duty=binding["locator"],
    source=binding["source"],
    reader=binding["reader"],
    parents={k: parents[k]["material"] for k in sorted(parents)},
  )
  return traced.material(
    study.SCOPE["family"], binding["source"], "auxiliary/" + binding["locator"], f, fingerprint(version), trace
  )


def assemble(bindings, root, version):
  check(version == engine(), "Changed composite method")
  materials = {k: create(r["inputs"], r["witnesses"], version) for k, r in bindings.items() if not r["blocked"]}
  return Group(study, materials, root, version["engine"])
