"""Read a fixed history of public observations and submitted objects. Never run a model or submitted program."""

from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import sys
import tarfile

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ROOT = LAB.parents[1]
EVIDENCE = LAB / "evidence"
sys.path[:0] = [str(ROOT / "tools/assessment_lab/scenarios"), str(LAB)]
import instruments as view  # noqa:E402,F401
import answer_capture  # noqa:E402
import visible_model as runner  # noqa:E402
import verified_runs as vr  # noqa:E402
from counterexamples import rebuild as extract  # noqa:E402
from texsys.strict_json import loads  # noqa:E402
from instruments import check, file_sha, fingerprint, MODELS  # noqa:E402

RAW = {
  "declared": [("37/tiers/declared", ("dev", "first", "second"))],
  "paired": [("37/tiers/paired", ("dev", "second"))],
  "clearance": [("35/cuts", ("dev", "first", "second"))],
  "joint": [("39/release", ("dev",))],
  **{
    s: [("34/release/" + s, ("dev",)), ("34/supplement/release/" + s, ("dev", "second"))]
    for s in ("dualfeed", "central")
  },
}
TURN_FILES = {"action.json", "feedback.json", "authoritative.json", "design.json"}
TASK_FILES = {"contract.json", "certificate.json", "record.json", "instruction.md", "design.json", "qa.json"}
CHANNELS = ("direct", "program")


def digest(raw):
  return "sha256:" + sha256(raw).hexdigest()


def sealed(p, pin):
  return loads(extract.sealed(p, pin).decode())


@dataclass
class Files:
  items: dict
  path: str = ""

  def __truediv__(self, name):
    return Files(self.items, (self.path + "/" if self.path else "") + name)

  @property
  def name(self):
    return PurePosixPath(self.path).name

  def read_bytes(self):
    return self.items[self.path]

  def read_text(self):
    return self.read_bytes().decode()

  def json(self):
    return loads(self.read_text())


def archive(root, name, info, selection):
  check(name == Path(name).name and name.endswith(".tar.gz"), "Wrong archive name")
  data = extract.sealed(root / name, info["archive"])
  prefix = name.removesuffix(".tar.gz") + "/"
  result = {}
  with tarfile.open(fileobj=BytesIO(data), mode="r|gz") as source:
    for entry in source:
      if entry.isdir():
        continue
      check(entry.isreg() and entry.name.startswith(prefix), "Unrecognized member")
      key = entry.name.removeprefix(prefix)
      p = PurePosixPath(key)
      check(not p.is_absolute() and ".." not in p.parts and str(p) == key, "Invalid entry")
      if p.name not in selection:
        continue
      check(key not in result and entry.size <= 16 * 1024**2, "Ambiguous input")
      result[key] = source.extractfile(entry).read()
  return Files(result)


def task(item):
  raw = item / "environment/public/record.json"
  text = item / "instruction.md"
  public, word = runner.active.view(raw.json(), text.read_text(), item.name)
  info = dict(
    observation=runner.active.fingerprint([public, word]),
    source_instruction=digest(text.read_bytes()),
    source_record=digest(raw.read_bytes()),
  )
  profile = (item / "tests/contract.json").json()
  cert = (item / "tests/certificate.json").json()
  v = profile["recipe"]
  check(
    fingerprint(profile) == fingerprint((item / "environment/public/contract.json").json())
    and profile["digest"] == cert["contract"] == (item / "environment/public/record.json").json()["contract"]
    and fingerprint(public["observed"]) == fingerprint(v["observed"]) == profile["source"]["facts"]
    and fingerprint(public["study"]) == fingerprint(v["study"]),
    "Unlinked observation",
  )
  return dict(
    task=item.name,
    public=public,
    word=word,
    profile=profile,
    certificate=cert,
    link=dict(**info, contract=profile["digest"]),
  )


def compatible(scope, record):
  p = record["profile"]
  # Deliberately compare the whole public view and the evaluator, without the opaque source name or score.
  return fingerprint(
    [
      scope,
      record["link"]["observation"],
      p["recipe"],
      p["format"],
      p["runtime"],
      p["budget"],
      record["certificate"]["method"],
    ]
  )


def binding(scope, before, now):
  if compatible(scope, before) != compatible(scope, now):
    return "incompatible"
  if before["profile"]["digest"] == now["profile"]["digest"]:
    check(
      fingerprint(before["profile"]) == fingerprint(now["profile"])
      and fingerprint(before["certificate"]) == fingerprint(now["certificate"]),
      "Contradictory evidence",
    )
    return "identical"
  if before["profile"]["source"]["seal"] == now["profile"]["source"]["seal"]:
    return "same_material"
  if before["primary"] == now["primary"]:
    return "same_primary"
  if before["primary"][0] == now["primary"][0]:
    return "same_file"
  return "other_material"


def history_pins():
  keys = {}
  for scope, sets in RAW.items():
    for folder, phases in sets:
      for phase in phases:
        key = "transfer-" + folder + "/trial-" + phase
        r = EVIDENCE / key
        keys[key] = dict(
          scope=scope,
          phase=phase,
          origins=provenance(scope, folder, phase),
          review=file_sha(r / "audit/review.json"),
          responses=file_sha(r / "responses.json"),
        )
  return keys


def manifest(key, info):
  root = EVIDENCE / key
  proof = sealed(root / "audit/review.json", info["review"])
  old = sealed(root / "input.json", proof["inputs"])
  turns = sealed(root / "responses.json", info["responses"])
  check(
    turns["controls"] == proof["inputs"]
    and proof["protocol"] == old["method"]
    and old["phase"] == info["phase"]
    and turns["method"] == file_sha(Path(answer_capture.__file__))
    and old["code"] == file_sha(Path(vr.__file__)),
    "Mismatched trial",
  )
  return proof, old, turns


def catalogue(pins, scope):
  for key, item in pins.items():
    if item["scope"] != scope:
      continue
    proof, old, turns = manifest(key, item)
    previous = proof["groups"][item["phase"]]
    links = old["links"]["bindings"]
    check(
      previous["actions"].keys() == links.keys()
      and all(old["units"][k]["contract"] == r["contract"] for k, r in links.items()),
      "Missing history",
    )
    yield key, item, proof, turns, links


def open_trials(root, identity, proof, receipts, links):
  phase = identity["phase"]
  scope = identity["scope"]
  stored = proof["archives"]
  check(len(stored) == 2, "Changed deliveries")
  tasks, source = [next(k for k in stored if k.startswith(prefix)) for prefix in ("texsys-harbor-v", "transfer-")]
  old = archive(root, tasks, stored[tasks], TASK_FILES) / phase / "primary"
  model = archive(root, source, stored[source], TURN_FILES | {"run.json"}) / phase
  run = model / "run.json"
  log = run.json()
  check(
    log["scripts"] == runner.code_pins(MODELS[scope].proof)
    and log["model"] == vr.paired.MODEL
    and (log["temperature"], log["max_tokens"], log["max_turns"]) == (0, 3072, 3)
    and receipts["trace"] == digest(run.read_bytes())
    and set(log["results"]) == set(CHANNELS)
    and all(r.keys() == links.keys() for r in log["results"].values()),
    "Changed script or run",
  )
  calls = {(j["task"], j["role"], j["index"]): j for j in receipts["requests"]}
  check(
    len(calls)
    == len(receipts["requests"])
    == sum(len(r["turns"]) for rows in log["results"].values() for r in rows.values()),
    "Request count",
  )
  return old, model, log, calls


def actions(before, model, log, calls):
  key = before["task"]
  for role in CHANNELS:
    trial = log["results"][role][key]
    check(
      trial["task"] == key and all(trial[n] == v for n, v in before["link"].items() if n != "contract"),
      "Wrong public view",
    )
    prompt = runner.program.POLICY if role == "program" else runner.base.PROTOCOL
    runner.active.prompt_chain(log["model"], prompt, before["public"], before["word"], model / role, trial)
    for i, step in enumerate(trial["turns"], 1):
      item = calls[key, role, i]
      check(all(item[k] == step[k] for k in ("status", "index", "request", "response")), "Unbound response")
      path = model / role / key / str(i)
      row = {v: step[v] for v in ("status", "index", "request", "response")}
      submission = step["status"] != "protocol"
      if not submission:
        check(
          not step["reward"] and (path / "feedback.json").json() == dict(invalid_action=step["error"]),
          "Protocol rewarded",
        )
      yield (
        role,
        dict(
          **row,
          feedback=(path / "feedback.json").json(),
          move=(path / "design.json").json() if submission else None,
          authority=(path / "authoritative.json").json() if submission else None,
        ),
      )


def provenance(scope, folder, phase):
  if scope in ("declared", "paired"):
    paths = ["transfer-37/tiers/" + phase + ".json", "transfer-37/firmware.json"]
  else:
    paths = [("transfer-35/cuts/release" if scope == "clearance" else "transfer-" + folder) + "/" + phase + ".json"]
  return {p: file_sha(EVIDENCE / p) for p in paths}


def raw_origins(info):
  """Link a released task to its primary file and location. Auxiliary witnesses may still differ."""
  scope = info["scope"]
  payload = {k: sealed(EVIDENCE / k, v) for k, v in info["origins"].items()}
  report = next(v for k, v in payload.items() if k.endswith("/" + info["phase"] + ".json"))
  tags = {}
  if scope in ("declared", "paired"):
    stamp = report["releases"][scope]
    configs = payload["transfer-37/firmware.json"]["configurations"]
    for k, c in report["records"].items():
      for side, slot in c["slots"].items():
        if (side == "all") != (scope == "declared"):
          continue
        check(slot not in tags and configs[k]["phase"] == info["phase"], "Duplicate or misplaced configuration")
        tags[slot] = [configs[k]["source"]["raw"], scope + "_" + side]
  else:
    stamp = report["group"]
    if scope == "clearance":
      tags = {k: [k, scope] for k in stamp["entries"]}
    elif scope == "joint":
      for row in report["sources"].values():
        for k in row["scopes"]:
          if k not in stamp["entries"] or not stamp["entries"][k].get("task"):
            continue
          tags[k] = [row["origin"]["source"], "auxiliary/" + report["checks"][k]["claim"]]
    else:
      for row in report["inputs"].values():
        for k, m in row["claims"].items():
          if scope in m["routes"]:
            origin = [row["source"], scope + "/" + m["trace"]]
            check(tags.setdefault(k, origin) == origin, "Inconsistent claim")
  return {v["task"]: (tags[k], v["contract"]) for k, v in stamp["entries"].items() if "task" in v}
