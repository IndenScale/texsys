"""Extract small data-only regression inputs from signed-off study receipts and local dispatch archives."""

from argparse import ArgumentParser
from io import BytesIO
from hashlib import sha256
import json
from pathlib import Path
import sys
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "src"))
from texsys.evidence import canonical_json_digest as pin  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

SEALS = {
  "37/release/trial-dev/response-faults": "86b19b322e797b8214c0290423a42b46d958e15d672b2bab4a31032a73e4d0b2",
  "39/release/trial-dev/response-flows": "35bf653359616be440b7775ecd1ae485ff2b1c6e5e51d43ef8318d23575d2144",
  "43/results/dev/exercise": "ac67551852c20ae988bb16ba9818c2c5417416a28a9ab05be2780e3b6c35fe1e",
  "43/results/dev/stamp": "79eb9a0f6ac1b89f273104f08129595e1be65ab44e992be0ae895eaabb1d3916",
  "43/packages/bundle-v43-planes-dev": "23ef83b1a32266eaa1c1bf2ce6d6e59676ad6bc2c4634b87bdc56d150a3d438a",
}


def expect(ok, note):
  if not ok:
    raise ValueError(note)


def sealed(path, digest):
  if path.is_symlink() or not path.is_file():
    raise ValueError(f"Expected local evidence {path.name}")
  data = path.read_bytes()
  expect("sha256:" + sha256(data).hexdigest() == digest, f"Evidence changed: {path.name}")
  return data


def evidence(index, digest=None):
  file = HERE.parent / "evidence" / f"transfer-{index}.json"
  return loads(sealed(file, digest or "sha256:" + SEALS[index]).decode())


class Bundle:
  """Open regular members by their exact name. Do not extract a filesystem or load executable content."""

  def __init__(self, root, filename, receipt):
    self.name = filename
    self.digest = receipt["archive"]
    self.archive = tarfile.open(fileobj=BytesIO(sealed(root / filename, self.digest)), mode="r:gz")
    names = self.archive.getnames()
    expect(len(names) == len(set(names)), "Repeated member")

  def get(self, member):
    p = self.archive.getmember(self.name.removesuffix(".tar.gz") + "/" + member + ".json")
    expect(p.isreg() and p.size <= 4 * 1024**2, "Invalid input")
    return loads(self.archive.extractfile(p).read().decode())


def clipped(b, task, ref, bad, decision, provenance, *, folder="dev/"):
  def get(member):
    return b.get(f"{folder}primary/tasks/{task}/{member}")

  contract = get("tests/contract")
  cert = get("tests/certificate")
  expect(cert["contract"] == contract["digest"], "Wrong certificate")
  return dict(
    format="texsys.replay.pair/1",
    trace=dict(archive=b.name, sha256=b.digest, task=task, **provenance),
    profile=contract,
    certificate=cert,
    positive=dict(design=get("solution/design"), decision=ref),
    negative=dict(design=bad, decision=decision),
  )


def collect(root):
  for version, scope, kind in ((37, "registered", "faults"), (39, "auxiliary", "flows")):
    base = f"{version}/release/trial-dev/"
    key = base + "response-" + kind
    trace = evidence(key)
    audit = evidence(base + "audit/review", trace["audit"])
    expect(not trace["disagreements"], "Unresolved disagreement")

    def dispatch(name, receipts=audit["archives"]):
      return Bundle(root, name, receipts[name])

    b = dispatch(f"texsys-harbor-v{version}-{scope}-dev.tar.gz")
    actions = audit["groups"]["dev"]["actions"]
    proof = dict(study=key, receipt="sha256:" + SEALS[key], review=trace["audit"])
    for label in ("time_only", "no_change_cost") if version == 37 else ("ignore_auxiliary",):
      sample = trace["examples"][label]
      task = sample["task"]
      choice, negative = ("design", "rejection") if version == 37 else ("move", "digest")
      yield (
        label,
        clipped(
          b,
          task,
          actions[task]["oracle"]["decision"],
          sample[choice],
          sample[negative],
          dict(**proof, origin="controlled", label=label),
        ),
      )
    if version == 39:
      # Deterministic first archived direct submission that encounters all three independent outages.
      model = dispatch("transfer-39-auxiliary-model-dev.tar.gz")
      run = model.get("dev/run")
      trials = run["results"]["direct"]
      outages = ["loss_" + i + "/feasible_transfer" for i in "ABC"]
      task, turn = next(
        (t, r)
        for t, v in sorted(trace["records"].items())
        if v["totals"]["direct"].get("normal_only")
        for r in trials[t]["turns"]
        if r["rules"] == outages
      )
      sub = f"dev/direct/{task}/{turn['index']}/"
      design = model.get(sub + "design")
      report = model.get(sub + "authoritative")
      expect(
        model.get(sub + "action") == dict(design=design)
        and pin(design) == turn["candidate"]
        and turn["status"] == report["status"] == "fail",
        "Model action changed",
      )
      label = "normal_only"
      provenance = dict(
        **proof,
        origin="archived_direct",
        label=label,
        model_archive=model.name,
        model_digest=model.digest,
        action=turn,
        feedback=model.get(sub + "feedback"),
        model=run["model"],
      )
      yield label, clipped(b, task, actions[task]["oracle"]["decision"], design, report["digest"], provenance)
  key = "43/results/dev/exercise"
  exercise = evidence(key)
  stamp = evidence("43/results/dev/stamp")
  b = Bundle(root, "texsys-harbor-v43-planes-dev.tar.gz", evidence("43/packages/bundle-v43-planes-dev")["data"])
  label = "single_end"
  source, case = next(
    (k, c) for k, c in sorted(exercise.items()) if c[label]["status"] == "fail" and c[label]["delta"] == 0
  )
  task = stamp["entries"][source]["task"]
  part = clipped(
    b,
    task,
    case["reference"]["digest"],
    case[label]["candidate"],
    case[label]["digest"],
    dict(origin="controlled", label=label, study=key, receipt="sha256:" + SEALS[key], subject=source),
    folder="",
  )
  expect(pin(part["positive"]["design"]) == pin(case["reference"]["candidate"]), "Mismatched projection")
  yield label, part


def encode(data):
  return (json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def produce(root):
  parts = {}
  for name, doc in collect(root):
    expect(name not in parts, "Collision")
    parts[name] = encode(doc)
  index = encode({name: "sha256:" + sha256(data).hexdigest() for name, data in parts.items()})
  return dict(parts, manifest=index)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("--artifacts", type=Path, default=ROOT / "build/engineering")
  parser.add_argument("--out", type=Path)
  args = parser.parse_args()
  data = produce(args.artifacts)
  if args.out:
    args.out.mkdir(parents=True, exist_ok=False)
    for key, value in data.items():
      (args.out / (key + ".json")).write_bytes(value)
  else:
    for key, value in data.items():
      expect((HERE.parent / "evidence/counterexamples" / (key + ".json")).read_bytes() == value, f"Mismatch in {key}")
  print("sha256:" + sha256(data["manifest"]).hexdigest(), sum(map(len, data.values())))
