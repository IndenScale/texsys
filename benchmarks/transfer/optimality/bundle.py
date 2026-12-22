"""Pack complete task trees, retaining proof scope and preserving upstream hard references."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from registration import overlay as opt, verify, check, file_sha, read, save, FROZEN  # noqa:E402
from offline import pack, batch  # noqa:E402


def copy_tasks(home, name, pin, out):
  earlier = home.parent / "mixed18"
  raw, base = {
    "dev-a": (earlier / "panel/raw/dev", earlier / "r1"),
    "previous-a": (earlier / "panel/raw/reserve", earlier / "first"),
    "unseen-first": (home / "panel/raw", home / "before"),
  }[name]
  tag = home / name
  data, _, original = opt.original(raw, base, tag, pin)
  jobs = defaultdict(dict)
  for key, row in data["contracts"].items():
    if not (row["admission"] == "pass" and row["primary"]):
      continue
    task = Path(row["package"])
    job = original["tasks"][key]
    check(job["contract"] == row["contract"] and row["package"] == job["package"], "Wrong task link")
    jobs[str(task.parent.parent)][task.name] = job
  check(jobs.keys() == data["deliveries"].keys(), "Datasets differ")
  source = tag / "release/harbor"
  shutil.copytree(source, out / "harbor")
  contents = {}
  for key, items in jobs.items():
    tier = out / "harbor" / key
    check(opt.digest(opt.inventory(tier)) == data["deliveries"][key]["snapshot"], "Corrupt copy")
    details = batch(tier, items)
    proofs = {}
    for task, rec in items.items():
      unit = tier / "tasks" / task
      profile = read(unit / "tests/contract.json")
      certificate = read(unit / "tests/certificate.json")
      check(opt.attainment.engine(unit / "tests") == certificate["engine"], "Different private engine")
      opt.attainment.recover(profile, certificate)
      ref = read(unit / "solution/design.json")
      hard, merit = opt.attainment.assess(profile, certificate, opt.attainment.encode(ref))
      check(
        hard["status"] == "pass" and rec["contract"] == hard["contract"] and merit["quality_available"], "Failed bundle"
      )
      proofs[task] = dict(
        contract=rec["contract"],
        certificate=certificate["digest"],
        form=rec["form"],
        public=rec["public"],
        hard=hard["digest"],
        quality=merit["digest"],
        exact=merit["exact_ratio"],
      )
    contents[key] = dict(**details, items=proofs)
  check(sum(len(g["items"]) for g in contents.values()) == data["summary"]["packages"], "Unverified delivery")
  return dict(receipt=pin, raw=data["source"], summary=data["summary"], datasets=contents)


def deliver(home, seal, pin):
  verify(home, seal)
  for name, tag, label in [
    ("unseen-first", pin, ""),
    ("previous-a", FROZEN["previous-a/receipt.json"], "-previous"),
    ("dev-a", FROZEN["dev-a/receipt.json"], "-dev"),
  ]:
    filename = "texsys-harbor-v19" + label + ".tar.gz"
    root = home / "archives"
    root.mkdir(exist_ok=True)
    target = root / filename
    with TemporaryDirectory(dir=root) as tmp:
      base = Path(tmp)
      output = base / "dataset"
      body = copy_tasks(home, name, tag, output)
      doc = dict(
        format="texsys.optimality.archive/1",
        cohort=name,
        registration=seal,
        product_release=False,
        hard="reward",
        objective="efficiency",
        optimal="at_bound",
        criterion="Feasible designs only. Compare the exact ratio inside each task. The shipped solution keeps the original hard-only witness.",
        **body,
      )
      digest = save(output / "index.json", doc)
      first = pack(output, target if not target.exists() else base / filename)
      check(file_sha(target) == first["archive"], "Existing archive changed")
      (base / "copy").mkdir()
      second = pack(output, base / "copy" / filename)
      check(first == second, "Unstable packaging")
      result = dict(
        first,
        filename=filename,
        index=digest,
        pin=tag,
        study=seal,
        exporter=file_sha(Path(__file__)),
        datasets={k: v["tasks"] for k, v in doc["datasets"].items()},
        repeat=True,
      )
      print(name, save(home / (name + "-archive.json"), result), result["datasets"], first["archive"], flush=True)
  verify(home, seal)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("seal")
  p.add_argument("pin")
  a = p.parse_args()
  deliver(a.home.resolve(), a.seal, a.pin)
