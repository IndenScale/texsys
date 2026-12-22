"""Deduplicate issued designs by evaluator equivalence, without reassigning a contract to another product."""

from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intake_studies import trusted, policy, batch, check, read, fingerprint, file_sha, STUDIES  # noqa:E402

delivery = batch.lib.delivery


class Selection:
  def __init__(self, study, engine, exclude):
    self.study = study
    self.engine = engine
    self.exclude = set(exclude)
    self.choices = {}
    self.by_form = {}
    self.sources = {}

  def add(self, name, g, stamp):
    check(name not in self.sources and g.engine == self.engine, "Unregistered scope or repeated source")
    self.sources[name] = stamp["release"]
    if not stamp["summary"]["records"]:
      return
    root = g.restored(stamp)
    report = read(root / "report.json")["tasks"]
    folder = root / "harbor" / "primary"
    qa = read(folder / "qa.json")
    guide = tomllib.loads((folder / "dataset.toml").read_text())
    refs = {v["name"].rsplit("/", 1)[-1]: v for v in guide["tasks"]}
    check(
      len(refs) == len(guide["tasks"]) == stamp["summary"]["classes"]
      and qa["receipt"] == self.engine
      and refs.keys() == qa["results"].keys() == {k for k, r in report.items() if r["representative"] == k},
      "Unexpected representative set",
    )
    lookup = {r["task"]: k for k, r in stamp["entries"].items() if r.get("task")}
    check(lookup.keys() == report.keys(), "Unassigned task")
    for t, r in report.items():
      key = r["form"]
      self.by_form.setdefault(key, []).append([name, t])
      if t not in refs or key in self.exclude:
        continue
      evidence = qa["results"][t]
      check(
        evidence["contract"] == r["contract"] and len(evidence["controls"]) == stamp["entries"][lookup[t]]["controls"],
        "Changed controls",
      )
      candidate = (t, name, folder / "tasks" / t, refs[t], evidence)
      if key not in self.choices or candidate[:2] < self.choices[key][:2]:
        self.choices[key] = candidate

  def ship(self, directory, tag):
    check(self.by_form.keys() - self.exclude == self.choices.keys(), "Wrong exclusions")
    groups = {}
    witnesses = {}
    qa = {}
    token = fingerprint([tag, self.sources, sorted(self.choices)])
    result = dict(
      engine=self.engine,
      sources=self.sources,
      excluded=sorted(self.by_form.keys() & self.exclude),
      forms=len(self.by_form),
      emitted=0,
      selection=token,
      representatives=groups,
    )
    if not self.choices:
      return result
    manifest = delivery.DatasetManifest(
      dataset=dict(name="texsys/" + tag, version="44.1.0-" + token[7:23], description=self.study.SCOPE["title"])
    )
    directory.mkdir(exist_ok=True, parents=True)
    destination = directory / ("texsys-harbor-" + tag + ".tar.gz")
    with TemporaryDirectory(dir=directory) as tmp:
      dest = Path(tmp) / "pack"
      root = dest / "primary"
      for key, (t, name, folder, ref, evidence) in sorted(self.choices.items()):
        check(t not in qa, "Repeated task id")
        output = root / "tasks" / t
        shutil.copytree(folder, output)
        task = delivery.Task(output)
        check(
          ref["digest"] == "sha256:" + delivery.Packager.compute_content_hash(output)[0]
          and ref["name"] == task.name
          and task.config.environment.network_mode.value == "no-network"
          and task.config.verifier.environment_mode.value == "separate",
          "Changed task or runtime",
        )
        manifest.tasks.append(delivery.DatasetTaskRef(**ref))
        qa[t] = evidence
        groups[key] = dict(shard=name, task=t, contract=evidence["contract"], digest=ref["digest"])
        witnesses[key] = sorted(self.by_form[key])
      delivery.put(root / "dataset.toml", manifest.to_toml())
      delivery.put(root / "qa.json", dict(receipt=self.engine, results=qa))
      archive = batch.trial_set.paired.pack
      first = archive(dest, Path(tmp) / destination.name)
      check(first == archive(dest, destination) and file_sha(destination) == first["archive"], "Inconsistent package")
      result.update(data=first, emitted=len(qa), members=witnesses)
    return result


def publish(sources, excluded, directory, tag, method):
  check(policy() == method and excluded.keys() == STUDIES.keys() and sources, "Wrong publication policy")
  selected = {scope: Selection(s, method["scopes"][scope]["engine"], excluded[scope]) for scope, s in STUDIES.items()}
  for label, (out, pin, inputs) in sorted(sources.items()):
    groups, _, _, _ = trusted(out, pin, method, inputs)
    for scope, (g, _, _, stamp) in groups.items():
      selected[scope].add(label, g, stamp)
  return {scope: obj.ship(directory, tag + "-" + scope) for scope, obj in selected.items()}
