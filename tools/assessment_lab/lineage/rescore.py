"""Replay a sealed proposal and rescore another submission with the exact task's own verifier."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FACTORY = ROOT / "tools/environment_factory"
sys.path[:0] = [str(HERE.parent / "scenarios"), str(FACTORY / "fabrics"), str(FACTORY / "capacity_facts")]
import projection  # noqa:E402
import instruments as graphics  # noqa:E402
import plane_study  # noqa:E402
import capacity_links  # noqa:E402
from instruments import check, fingerprint, traced, file_sha  # noqa:E402

SCOPE = {"declared": graphics.MODELS["declared"], "planes": plane_study, **capacity_links.MODELS}
BAD = {
  "declared": "alias",
  "planes": "deficit",
  "joint": "overbook",
  "cabinet": "nominal",
  "central": "outage",
  "dualfeed": "skip_healthy",
}
assert SCOPE.keys() == BAD.keys()
FORMAT = "texsys.lineage.submission/1"
EVIDENCE = ROOT / "benchmarks/transfer/evidence"
__all__ = [
  "SCOPE",
  "EVIDENCE",
  "FORMAT",
  "check",
  "fingerprint",
  "file_sha",
  "traced",
  "closure",
  "score",
  "compare",
  "projection",
]


def closure():
  return dict(
    format=FORMAT,
    render=projection.closure(),
    replay=file_sha(Path(__file__)),
    engines={name: traced.policy(traced.Driver(study, [])) for name, study in SCOPE.items()},
  )


def score(item, move, *, render=True):
  k = item["scope"]
  model = SCOPE[k]
  profile, certificate = item["profile"], item["certificate"]
  rule = profile["recipe"]
  check(
    rule["family"] == model.SCOPE["family"] and certificate["contract"] == profile["digest"] == item["contract"],
    "Unbound task",
  )
  if k in ("declared", "joint"):
    return projection.display(graphics.evaluate(k, profile, certificate, move, visual=render))
  client = traced.lib.qualified
  hard = client.judge(profile, model.kernel, None if move is None else traced.lib.encode(move))
  quality = client.earned(profile, hard, certificate, model.proof)
  value = model.proof.calculate(rule, move)
  check(
    not hard["product_release"]
    and hard["reward"] == int(value is not None)
    and (hard["quality"]["value"] if hard["quality"] else None) == value,
    "Independent calculation differs",
  )
  return projection.display(dict(design=move, decision=hard, merit=quality))


def compare(contract, expected, scope, packet):
  check(packet["name"] == expected and packet["profile"]["digest"] == contract, "Moved historical task")
  item = dict(
    task=expected, scope=scope, contract=contract, profile=packet["profile"], certificate=packet["certificate"]
  )
  options = {}
  for key in ["reference", "alternative", BAD[scope]]:
    candidate = packet["choices"][key]
    result = score(item, candidate, render=key != "overbook")
    check(
      result["decision"]["digest"] == packet["controls"][key]["digest"]
      and result["merit"]["digest"] == packet["grades"][key]["digest"]
      and result["decision"]["status"] == ("fail" if key == BAD[scope] else "pass"),
      "Changed task decision",
    )
    options[key] = result
  if scope == "joint":
    # One fewer UPS, within the declared inventory range. No clipping of invalid historical choices.
    design = packet["choices"]["reference"]["plan"].copy()
    ix = max(range(3, 8, 2), key=lambda i: design[i])
    if design[ix] > 1:
      design[ix] -= 1
      reduced = score(item, dict(plan=design))
      check(reduced["decision"]["status"] == "fail", "Cheaper than the certified lower bound")
      options["reduced"] = reduced
  check(
    options["reference"]["merit"]["gap"] == 0 and options["alternative"]["merit"]["gap"] > 0,
    "Lost contrast in valid plans",
  )
  record = dict(item=item, options=options)
  projection.portable(record)
  return record
