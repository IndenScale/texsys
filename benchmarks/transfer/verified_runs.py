"""Pair a signed batch with the existing visible runner, control policies and isolated replay."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "telemetry")]
import paired_quality as paired  # noqa:E402
from publish import file_digest, fingerprint, load, require, put  # noqa:E402

sys.path.append(str(HERE / "intake"))
from shipment import pack  # noqa:E402


def read(path):
  return load(path, max_bytes=128 * 1024**2)


def sign(path, record):
  if not path.exists():
    put(path, record)
  require(fingerprint(read(path)) == fingerprint(record), "Cannot replace sealed evidence")
  return file_digest(path)


def packets(release):
  report = read(release / "report.json")
  tasks = report["tasks"]
  basis = {}
  units = {}
  for name, item in tasks.items():
    rep = item["representative"]
    part = release / "parts" / item["source"]
    packet = read(part / "packet.json")
    profile = packet["profile"]
    require(
      name == packet["name"]
      and item["contract"] == profile["digest"]
      and item["form"] == tasks[rep]["form"]
      and report["subjects"][item["source"]]["task"] == name,
      "Detached contract",
    )
    units[name] = dict(**item, observation=profile["source"]["facts"], decision=fingerprint(packet))
    if name == rep:
      basis[name] = packet
  require(
    {v["representative"] for v in units.values()} == basis.keys()
    and len(basis) == len({v["form"] for v in units.values()}),
    "Ambiguous representatives",
  )
  return units, basis


def common(release):
  options = {}
  counts = Counter()
  for p in (release / "parts").glob("*/packet.json"):
    plan = read(p)["choices"]["reference"]
    code = fingerprint(plan)
    counts[code] += 1
    options[code] = plan
  require(counts, "Missing calibration choices")
  best = min(counts, key=lambda k: (-counts[k], k))
  return dict(plan=options[best], support=counts[best], records=sum(counts.values()), distinct=len(counts))


class Evaluation:
  def __init__(self, root, phase, source, evaluator, policy, method, headline, study, version):
    self.path = root
    self.phase = phase
    self.source = source
    self.tier = source / "harbor/primary"
    self.evaluator = evaluator
    self.policy = policy
    self.method = method
    self.headline = headline
    self.study = study
    self.version = version

  def inputs(self, pin=None):
    units, subset = packets(self.source)
    links = paired.register(self.tier) if subset else dict(bindings={})
    require(
      links["bindings"].keys() == subset.keys()
      and all(links["bindings"][k]["contract"] == units[k]["contract"] for k in subset),
      "Detached visible data",
    )
    require(self.method["model"] == paired.settings(self.evaluator.proof), "Inference settings changed")
    receipt = dict(
      format="texsys.design.trials/1",
      method=self.headline,
      phase=self.phase,
      study=self.study,
      units=units,
      links=links,
      code=file_digest(Path(__file__)),
    )
    path = self.path / "input.json"
    if pin:
      require(file_digest(path) == pin and fingerprint(read(path)) == fingerprint(receipt), "Input mismatch")
    else:
      print(sign(path, receipt), len(units), len(subset), flush=True)
    return links, subset

  def execute(self, pin):
    require(pin, "Expected signed input")
    links, subset = self.inputs(pin)
    require(subset, "No eligible tasks")
    paired.execute(self.tier, self.path / "model" / self.phase, self.method["model"], links, self.evaluator.proof)

  def audit(self, pin):
    require(pin, "Expected signed input")
    links, subset = self.inputs(pin)
    require(subset, "No eligible tasks")
    target = self.path / "audit"
    require(not target.exists(), "Expected clean audit directory")
    study = self.phase
    source = self.path / "model"
    control = self.method["baseline"]
    result, probes = paired.analyze(
      self.tier,
      target,
      source / study,
      self.method["model"],
      links,
      study,
      subset,
      self.evaluator.judge,
      lambda r: self.policy(r, control["plan"]),
      dict(protocol=self.headline, manifest=pin, settings=control),
    )
    summary = paired.results(result["actions"])
    print({k: (v["passed"], v["optimal"]) for k, v in summary["summary"].items()}, flush=True)
    repeated = paired.enriched.verify_controls(probes)
    archives = {}
    for folder, key in [
      (source, "transfer-" + self.version + "-model-"),
      (target / "harbor", "texsys-harbor-v" + self.version + "-"),
    ]:
      name = key + study + ".tar.gz"
      seal = pack(folder, target / name)
      archives[name] = seal
      with TemporaryDirectory(dir=self.path) as tmp:
        require(pack(folder, Path(tmp) / name) == seal, "Unstable archive")
    require(self.inputs(pin)[0] == links, "Changed cohort")
    info = dict(
      format="texsys.design.trials-review/1",
      protocol=self.headline,
      inputs=pin,
      archives=archives,
      engine=paired.enriched.engine(),
      groups={study: result},
      results={study: summary},
      standalone=repeated,
    )
    review = target / "review.json"
    token = sign(review, info)
    paired.enriched.verified(review, token)
    print(token, repeated, flush=True)
    return token
