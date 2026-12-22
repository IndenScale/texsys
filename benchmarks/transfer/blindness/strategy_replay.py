"""Re-adjudicate frozen finite-space contracts; never run an archived script or a model-generated program."""

from dataclasses import dataclass
import gzip
from io import BytesIO
import tarfile
from functools import lru_cache
from pathlib import Path
import sys
from time import process_time_ns

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [
  str(HERE),
  str(HERE.parent / "decisions"),
  *(str(BASE / n) for n in ("response_controls", "travel", "time_series", "power_runs")),
]
import decision_archive as arc  # noqa:E402
from decision_archive import check, pin, encode, qualified  # noqa:E402
import strategy_actions as actions  # noqa:E402
import strategy_space as space  # noqa:E402
import lever  # noqa:E402
import lever_proof  # noqa:E402
import cyclic  # noqa:E402
import cyclic_proof  # noqa:E402
import envelope  # noqa:E402
import envelope_proof  # noqa:E402
import power_eval  # noqa:E402
import power_proof  # noqa:E402

MACHINES = {
  "lever": (lever, lever_proof),
  "cyclic": (cyclic, cyclic_proof),
  "all_windows": (envelope, envelope_proof),
  "metered_power": (power_eval, power_proof),
}
GROUPS = {
  "12": {"prior": ("single", "dev", "exact")},
  "13": {"prior": ("dev",)},
  "14": {"dev": ("dev", "joint"), "hold": ("first", "common")},
  "20-dev": {"prior": ("grid",), "dev": ("dev-i51",)},
  "20-first": {"first": ("first-i30", "first-i31", "first-i41", "first-i50", "first-t50")},
  "20-second": {"second": ("second-i20", "second-i21", "second-i40")},
  "22": {"additional": ("additional",), "external": ("external",)},
}
LIMIT = 2_000_000_000


@lru_cache(maxsize=8)
def releases(tag):
  version, _, suffix = tag.partition("-")
  legacy = int(version) < 18
  channel = "campaign" if legacy else ("audit" + ("-" + suffix if suffix else "") + "/review")
  path = version + "/" + channel
  report = arc.read(path)
  code = "texsys-harbor-v" + tag
  replay = (
    "transfer" + tag + "-model" if legacy else ("transfer-" + version + "-model" + ("-" + suffix if suffix else ""))
  )
  records = report["archives"]
  check(set(report["groups"]) == {g for phase in GROUPS[tag].values() for g in phase}, "Unrecorded split")
  return dict(
    index=path,
    receipt=arc.anchors()["transfer-" + path + ".json"],
    library=code,
    delivery=records["delivery" if legacy else code],
    replay=replay,
    model=records["model" if legacy else replay],
  ), report["groups"]


@dataclass
class Trial:
  tag: str
  phase: str
  group: str
  name: str
  profile: dict
  ticket: dict
  reference: dict
  original: dict

  @property
  def key(self):
    return "/".join((self.tag, self.group, self.name))

  @property
  def rule(self):
    return self.profile["recipe"]

  @property
  def family(self):
    return self.rule["family"]

  @property
  def domain(self):
    return "rig" if self.family == "lever" else "supply"

  @property
  def best(self):
    return self.ticket["proof"]["value"]

  def finite(self):
    kernel, checker = MACHINES[self.family]
    check(pin(self.profile) == pin(qualified.bind(self.rule, self.profile["source"], kernel)), "Public kernel differs")
    proof = self.ticket["proof"]
    check(pin(self.ticket) == pin(qualified.certificate(self.profile, proof, checker)), "Unbound proof")
    catalogue = (actions.fixture_space if self.domain == "rig" else actions.supply_space)(self.rule["study"])
    admitted = (checker.enumerate_all(self.rule) if checker is cyclic_proof else checker.feasible(self.rule))[0]
    problem = space.Problem.create(
      self.key, self.domain, catalogue, space.mask_from_hex(proof["masks"], len(catalogue))
    )
    problem.verify(admitted, proof)
    return problem

  def grade(self, choice, prior=None):
    kernel, proof = MACHINES[self.family]
    hard = qualified.judge(self.profile, kernel, None if choice is None else encode(choice))
    merit = qualified.earned(self.profile, hard, self.ticket, proof)
    value = merit["value"]
    check(
      proof.calculate(self.rule, choice) == value and (hard["status"] == "pass") == bool(value),
      "Public and protected results differ",
    )
    score = dict(
      choice=choice,
      status=hard["status"],
      value=value,
      decision=hard["digest"],
      merit=merit["digest"],
      optimal=merit["rewards"]["at_bound"],
      rejected=sorted({c["rule"] for c in hard["checks"] if c["status"] != "pass"}),
      reason=hard["issue"],
    )
    if prior is not None:
      check(
        all(score[k] == prior[k] for k in ("decision", "merit", "value", "status"))
        and merit["rewards"] == prior["rewards"],
        "Historical decision drift " + self.key,
      )
    return score

  def track(self, model, mode):
    legacy = int(self.tag.split("-")[0]) < 18
    prefix = (
      (self.group + ("-code" if mode == "program" else "-direct") if legacy else self.group + "/" + mode)
      + "/"
      + self.name
      + "/"
    )
    result = model.get(prefix + "result")
    prior = self.original[mode]
    turns = result["turns"]
    check(1 <= len(turns) == len(prior["history"]) <= 3, "Incomplete history")
    history = []
    last = None
    for i, (turn, item) in enumerate(zip(turns, prior["history"], strict=True), 1):
      check(
        turn["index"] == i and turn["status"] == item["status"] and turn["finish"] == item["finish"], "Turn mismatch"
      )
      head = prefix + str(i) + "/"
      if turn["status"] == "protocol":
        check(
          "candidate" not in turn
          and not turn["reward"]
          and model.name.removesuffix(".tar.gz") + "/" + head + "design.json" not in model.members,
          "Nonempty protocol failure",
        )
        grade = None
      else:
        choice = model.get(head + "design")
        grade = self.grade(choice, item)
        check(
          pin(choice) == turn["candidate"] and int(grade["status"] == "pass") == turn["reward"],
          "Submitted design drift",
        )
        record = model.get(head + ("checks" if legacy else "authoritative"))
        check(record["digest"] == grade["decision"], "Wrong score on file")
        last = i
      history.append(
        dict(
          index=i,
          request=turn["request"],
          response=turn["response"],
          finish=turn["finish"],
          status=turn["status"],
          score=grade,
        )
      )
    check(
      last == prior["original_index"] and (not legacy or result.get("submission") == last), "Changed submission order"
    )
    final = history[last - 1]["score"] if last else self.grade(None)
    check(all(prior[k] == final[k] for k in ("status", "value", "decision", "merit")), "Changed final action")
    return dict(history=history, last=last, final=final)

  def play(self, model):
    problem = self.finite()
    ref = self.grade(self.reference, self.original["oracle"])
    check(ref["optimal"] == 1, "Expected attained minimum")
    traces = {k: self.track(model, k) for k in ("direct", "program")}
    choices = {}
    times = {}
    for k, item in self.original.items():
      if "choice" in item:
        choices["original_" + k] = self.grade(item["choice"], item)
    if self.phase != "prior":
      for k, fn in actions.METHODS[self.family].items():
        begin = process_time_ns()
        proposal = fn() if k in ("blind", "full") else fn(self.rule)
        times[k] = process_time_ns() - begin
        late = times[k] > LIMIT
        scored = self.grade(None if late else proposal)
        if late:
          scored["timeout"] = True
        choices[k] = scored
      check(choices["blind"] == choices["original_constant"], "Historical blind plan differs")
    row = dict(
      key=self.key,
      phase=self.phase,
      domain=self.domain,
      engine=self.family,
      profile=self.profile["digest"],
      ticket=self.ticket["digest"],
      class_id=problem.identity,
      best=self.best,
      reference=ref,
      choices=choices,
      traces=traces,
    )
    return problem, row, times


class MemoryBundle(arc.rebuild.Bundle):
  """Read only documented members, without repeated decompression on backward seeks."""

  def __init__(self, root, filename, receipt):
    self.name = filename
    self.digest = receipt["archive"]
    blob = arc.sealed(root / filename, self.digest)
    check(len(blob) == receipt["bytes"], "Archive size differs")
    self.archive = tarfile.open(fileobj=BytesIO(gzip.decompress(blob)), mode="r:")
    names = self.archive.getnames()
    self.members = set(names)
    check(len(self.members) == len(names), "Duplicate archive entry")


def study(root, tag):
  metadata, cohorts = releases(tag)
  library = MemoryBundle(root, metadata["library"] + ".tar.gz", metadata["delivery"])
  model = MemoryBundle(root, metadata["replay"] + ".tar.gz", metadata["model"])
  try:
    for phase, names in GROUPS[tag].items():
      for group in names:
        expected = cohorts[group]["actions"]
        prefix = group + "/primary/tasks/"
        originals = {
          p.split("/")[4]
          for p in library.archive.getnames()
          if p.startswith(library.name.removesuffix(".tar.gz") + "/" + prefix) and p.endswith("/tests/certificate.json")
        }
        check(originals == set(expected), "Unmatched task catalog")
        for key, v in sorted(expected.items()):
          folder = prefix + key + "/"
          profile = library.get(folder + "tests/contract")
          check(pin(profile) == pin(library.get(folder + "environment/public/contract")), "Public input mismatch")
          yield (
            Trial(
              tag,
              phase,
              group,
              key,
              profile,
              library.get(folder + "tests/certificate"),
              library.get(folder + "solution/design"),
              v,
            ),
            model,
          )
  finally:
    library.archive.close()
    model.archive.close()
