"""Prove attainable objectives in an existing sealed portfolio. The public interface and original output stay intact."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import tomlkit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import enrich  # noqa:E402
from enrich import aggregate, require, attainment, file_digest, digest, version  # noqa:E402
from runtime import write, load  # noqa:E402
from harbor_pack import DatasetManifest, DatasetTaskRef, Packager, Task, inventory, put  # noqa:E402
from material import separate  # noqa:E402
import factory  # noqa:E402
import derive  # noqa:E402
from objective_cli import read as submission  # noqa:E402

ENTRY = 'from objective_cli import main\n\nif __name__ == "__main__":\n  main()\n'
read = aggregate.read
FORMAT = "texsys.optimality.publication/1"


def local(work, job):
  name = job["task"]
  release = work / job["route"] / "release"
  if job["route"] == "declaration":
    folder = release / "compiled" / name
    return read(folder / "contract.json"), read(folder / "reference.json")
  if job["route"] == "inventory":
    index = read(release / "catalog.json")["tasks"]
    located = read(release / "parts" / index[name]["scope"] / "jobs" / (name + ".json"))
    require(located[0] == name, "Inventory contract drift")
    return located[1], located[3]
  raise ValueError("No scalar worker for this contract")


def sources(raw, archive, pin):
  separate(raw, archive)
  root = factory.trusted(archive, pin)
  plan = read(root / "plan.json")
  derive.validate_source(raw, plan)
  return root, read(root / "report.json")


def prepare(task, profile, cert):
  require(not (task / "tests/certificate.json").exists(), "A certificate already exists")
  hard = read(task / "tests/contract.json")
  require(profile == hard == read(task / "environment/public/contract.json"), "Unbound task copies")
  require(cert["contract"] == profile["digest"], "Unexpected proof")
  for name in attainment.LIBRARY:
    require(not (task / "tests" / name).exists(), "Conflicting evaluator")
    shutil.copyfile(HERE / name, task / "tests" / name)
  put(task / "tests/score.py", ENTRY)
  write(task / "tests/certificate.json", cert)
  require(attainment.engine(task / "tests") == cert["engine"], "Mismatched private engine")
  path = task / "task.toml"
  obj = tomlkit.parse(path.read_text())
  obj["task"]["version"] = "19.0.0-" + cert["digest"][7:23]
  put(path, tomlkit.dumps(obj))


def install(work, root, group, units, proof):
  src = work / group
  qa = read(src / "qa.json")
  original = tomlkit.parse((src / "dataset.toml").read_text())
  earlier = {k["name"].split("/")[-1]: k["digest"] for k in original["tasks"]}
  packet = DatasetManifest(
    dataset=dict(
      name="texsys/optimality-" + group.replace("/", "-"),
      version="19.0.0-" + proof[7:23],
      description="An independent quality channel on unchanged, source-bound hard tasks",
    )
  )
  target = root / "harbor" / group
  manifest = {}
  for name, (job, profile, cert) in sorted(units.items()):
    before = src / "tasks" / name
    require(earlier[name] == "sha256:" + Packager.compute_content_hash(before)[0], "Old task hash changed")
    after = target / "tasks" / name
    shutil.copytree(before, after)
    prepare(after, profile, cert)
    case = Task(after)
    require(
      case.config.environment.network_mode.value == "no-network"
      and case.config.verifier.environment_mode.value == "separate",
      "Missing isolation",
    )
    require(
      inventory(after / "environment") == inventory(before / "environment")
      and inventory(after / "solution") == inventory(before / "solution")
      and file_digest(before / "instruction.md") == file_digest(after / "instruction.md"),
      "Public inputs or previous oracle changed",
    )
    require(
      file_digest(after / "environment/public/record.json") == job["public"]
      and qa["results"][name]["contract"] == profile["digest"],
      "Release drift",
    )
    manifest[name] = qa["results"][name]
    content = "sha256:" + Packager.compute_content_hash(after)[0]
    require(earlier[name] != content, "Missing proof overlay")
    packet.tasks.append(DatasetTaskRef(name=case.name, digest=content))
  put(target / "dataset.toml", packet.to_toml())
  put(target / "qa.json", dict(receipt=proof, results=manifest))
  return dict(
    tasks=len(manifest),
    source=file_digest(src / "dataset.toml"),
    manifest=file_digest(target / "dataset.toml"),
    origin=qa["receipt"],
    snapshot=digest(inventory(target)),
  )


def walk(run, info, root):
  work = run / "work"
  certificate_folder = root / "proofs"
  stream = defaultdict(dict)
  records = {}
  skipped = {}
  times = {}
  for k, job in sorted(info["tasks"].items()):
    started = perf_counter()
    if job["quality_certificate"] or job["family"] not in attainment.SUPPORTED:
      skipped[k] = dict(
        reason="external_certificate" if job["quality_certificate"] else "outside_target",
        contract=job["contract"],
        family=job["family"],
      )
      continue
    profile, ref = local(work, job)
    require(profile["digest"] == job["contract"], "Different source contract")
    entry, cert = enrich.compile_quality(profile, ref)
    require(entry["form"] == job["form"], "Decision class drift")
    entry.update(
      physical_group=[info["groups"][g]["source"] for g in job["group_ids"]],
      package=job["package"],
      primary=job["representative"] == job["task"],
    )
    if cert:
      path = cert["digest"][7:] + ".json"
      target = certificate_folder / path
      if target.exists():
        require(read(target) == cert, "Certificate collision")
      else:
        write(target, cert)
      entry["proof_file"] = str(target.relative_to(root))
      entry["file"] = file_digest(target)
      if entry["primary"]:
        member = Path(job["package"])
        name = member.name
        group = member.parent.parent.as_posix()
        require(
          name not in stream[group]
          and member.parent.name == "tasks"
          and not member.is_absolute()
          and ".." not in member.parts,
          "Unsafe or duplicate task path",
        )
        stream[group][name] = (job, profile, cert)
    times[k] = round(1000 * (perf_counter() - started), 5)
    records[k] = entry
  require(
    not records.keys() & skipped.keys() and (records.keys() | skipped.keys()) == info["tasks"].keys(),
    "Incomplete evaluation",
  )
  return records, skipped, stream, times


def supply(raw, archive, pin, out, engine):
  require(out.parent.is_dir() and not out.exists() and not out.is_symlink(), "Use a fresh publication directory")
  separate(raw, out)
  separate(archive, out)
  start = perf_counter()
  policy = version()
  require(engine == digest(policy), "Unpinned quality compiler")
  run, info = sources(raw, archive, pin)
  with TemporaryDirectory(dir=out.parent) as scratch:
    folder = Path(scratch) / "export"
    root = folder / "release"
    root.mkdir(parents=True)
    records, skipped, stream, elapsed = walk(run, info, root)
    identity = digest([policy, pin, records, skipped])
    shipping = {group: install(run / "work", root, group, units, identity) for group, units in sorted(stream.items())}
    proof_summary = enrich.summary(records.values())
    admitted = {r["package"] for r in records.values() if r["admission"] == "pass" and r["primary"]}
    require(sum(r["tasks"] for r in shipping.values()) == len(admitted), "Uncounted packages")
    proof_summary.update(
      all_input_contracts=len(info["tasks"]),
      excluded=dict(Counter(t["reason"] for t in skipped.values())),
      packages=len(admitted),
      tracks=len(shipping),
      primary=sum(v["primary"] for v in records.values()),
      certified_unbundled=sum(v["admission"] == "pass" and v["package"] not in admitted for v in records.values()),
    )
    contents = dict(
      format=FORMAT,
      source=pin,
      compiler=engine,
      contracts=records,
      excluded=skipped,
      deliveries=shipping,
      summary=proof_summary,
      product_release=False,
    )
    write(root / "report.json", contents)
    write(root / "policy.json", policy)
    require(version() == policy, "Engine changed")
    run2, data2 = sources(raw, archive, pin)
    require(run2 == run and data2 == info, "Unstable materials")
    content = digest(inventory(root))
    latency = round((perf_counter() - start) * 1000, 4)
    write(folder / "cost.json", dict(total_ms=latency, human_seconds=None, contracts_ms=elapsed))
    write(
      folder / "receipt.json",
      dict(content=content, source=pin, engine=engine, timing=file_digest(folder / "cost.json")),
    )
    seal = file_digest(folder / "receipt.json")
    require(not out.exists() and not out.is_symlink(), "Existing report")
    folder.rename(out)
  return dict(
    format=FORMAT, receipt=seal, content=content, source=pin, engine=engine, summary=proof_summary, total_ms=latency
  )


def trusted(folder, expected):
  receipt = folder / "receipt.json"
  require(
    folder.is_dir() and not folder.is_symlink() and expected and file_digest(receipt) == expected,
    "Invalid proof receipt",
  )
  require({p.name for p in folder.iterdir()} == {"cost.json", "release", "receipt.json"}, "Extra files")
  release = folder / "release"
  metadata = load(receipt)
  policy = version()
  require(
    file_digest(folder / "cost.json") == metadata["timing"]
    and digest(inventory(release)) == metadata["content"]
    and metadata["engine"] == digest(policy)
    and load(release / "policy.json") == policy,
    "Changed or unbound publication",
  )
  report = read(release / "report.json")
  require(
    report["format"] == FORMAT
    and report["source"] == metadata["source"]
    and report["compiler"] == metadata["engine"]
    and report["product_release"] is False
    and file_digest(receipt) == expected,
    "Detached report",
  )
  return report


def original(raw, archive, out, pin):
  separate(raw, out)
  separate(archive, out)
  data = trusted(out, pin)
  run, info = sources(raw, archive, data["source"])
  return data, run, info


def score(raw, archive, out, pin, key, candidate):
  data, run, info = original(raw, archive, out, pin)
  require(key in info["tasks"], "Unknown contract")
  if key not in data["contracts"]:
    raise ValueError("Use the contract's own specialist evaluator")
  row = data["contracts"][key]
  profile, _ = local(run / "work", info["tasks"][key])
  require(profile["digest"] == row["contract"], "Source or contract drift")
  raw_input = submission(candidate, profile["budget"]["bytes"])
  if row["admission"] == "pass":
    path = out / "release" / row["proof_file"]
    require(file_digest(path) == row["file"], "Stale certificate")
    hard, merit = attainment.assess(profile, load(path), raw_input)
  else:
    hard = attainment.evaluate(profile, raw_input)
    merit = dict(status="indeterminate", reason=row["reason"], quality_available=False)
  require(trusted(out, pin) == data, "Study changed during scoring")
  derive.validate_source(raw, read(run / "plan.json"))
  return dict(
    status=hard["status"],
    decision=hard,
    efficiency=merit,
    receipt=pin,
    source=data["source"],
    task=key,
    product_release=False,
  )


def verify(raw, archive, out, pin):
  data, _, _ = original(raw, archive, out, pin)
  with TemporaryDirectory(dir=out.parent) as scratch:
    again = supply(raw, archive, data["source"], Path(scratch) / "cold", data["compiler"])
    require(again["content"] == load(out / "receipt.json")["content"], "Quality replay mismatch")
  trusted(out, pin)
  return dict(content=again["content"], receipt=pin, replayed=True, cold_ms=again["total_ms"], summary=again["summary"])


def main():
  p = ArgumentParser(description=__doc__)
  commands = p.add_subparsers(dest="command", required=True)
  commands.add_parser("freeze")
  for mode in ("build", "verify", "score"):
    c = commands.add_parser(mode)
    for k in ("raw", "archive", "out"):
      c.add_argument(k, type=Path)
    c.add_argument("--expect", required=True)
    if mode == "build":
      c.add_argument("--engine", required=True)
    if mode == "score":
      c.add_argument("key")
      c.add_argument("candidate", type=Path)
  a = p.parse_args()
  if a.command == "freeze":
    print(digest(version()))
    return
  raw, archive, out = a.raw.absolute(), a.archive.absolute(), a.out.absolute()
  if a.command == "build":
    result = supply(raw, archive, a.expect, out, a.engine)
  elif a.command == "verify":
    result = verify(raw, archive, out, a.expect)
  else:
    result = score(raw, archive, out, a.expect, a.key, a.candidate)
  import json

  print(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False))
  if a.command == "score":
    raise SystemExit(factory.STATES[result["status"]])


if __name__ == "__main__":
  main()
