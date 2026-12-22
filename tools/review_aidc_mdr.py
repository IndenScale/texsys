"""对已重放的参考工程做失电供液承诺审查，保留校审稿和反例。"""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tomllib

from aidc_delivery.bundle import DEFAULT_PROJECT, _ensure_current, _receipt, location, verify
from mdr.assessment import catalog_basis
from mdr.register import external_sources, read
from mdr.transfer import inputs, review
from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.project import ProjectError


# Research reference controlled by the reviewer checkout, not the candidate project's proposed requirements.
HERE = Path(__file__).resolve().parent
REFERENCE = DEFAULT_PROJECT / "mdr"
ORIGINALS = HERE.parent / "refs/aidc/2026-12-14"
PINNED = {
  "catalog": "sha256:c6d9c4ccfb04fc48b5e300aa361a6369695918edbc9b51cfcff4e3c0ea64a156",
  "contract": "sha256:c1315fdb1824b8c46b008efb4db59bbe8bf84d78620e337fc36dda3a414f2830",
  "packages": "sha256:266c2c329fc126772d7ea479b48e89930236496f41652263fad474979d687640",
  "delivery_tools": "sha256:eae19fff47c61793d50ee5439e5dddb0c66008c94cddc9948d6920cfb5102b94",
  "sources": "sha256:1b08d7c430801d07aa7ab8fb4671d97c5b421706b26d43fe30bc40d6fe36e5dc",
  "verifiers": "sha256:704e392cd368e9aca9feadf8d2c8a93702a7ae0dba2a51acb6ea054497510f1b",
}


def verifier_digest():
  return canonical_digest({f.name: file_digest(f) for f in (HERE / "mdr").glob("*.py")})


def _basis(root):
  delivery = location(root)
  contract = read(REFERENCE / "transfer.json")
  receipt = _receipt(delivery)
  report = read(delivery / "build/build.json")
  # Relocating a locked project can change relative paths. verify() still checks the complete project lock.
  packages = tomllib.loads((root / "texsys.lock").read_text())["packages"]
  catalog, documents = catalog_basis(read(delivery / "src/selection-library.json"), ORIGINALS)
  observed = {
    "catalog": catalog,
    "contract": canonical_digest(contract),
    "packages": canonical_digest([{k: v for k, v in p.items() if k != "path"} for p in packages]),
    "delivery_tools": canonical_digest(receipt["tools"]),
    "sources": canonical_digest(report["toolchain"]["sources"]),
    "verifiers": verifier_digest(),
  }
  mismatch = [key for key in PINNED if observed[key] != PINNED[key]]
  if mismatch:
    raise ValueError("独立研究基线已改变，需复审 " + ", ".join(mismatch))
  proposal = read(root / "mdr/transfer.json")
  trials = read(REFERENCE / "trials.json")
  identity = {
    **observed,
    "documents": documents,
    "lock": file_digest(root / "texsys.lock"),
    "toolchain": report["toolchain_digest"],
    "external": canonical_digest(external_sources(root / "mdr", contract["external"])),
    "proposal": canonical_digest(proposal),
    "trials": canonical_digest(trials),
    "delivery": receipt["snapshot"],
    "manifest": receipt["digest"],
    "driver": file_digest(Path(__file__)),
  }
  return contract, proposal, trials, identity


def replay(root):
  root = root.resolve()
  contract, proposal, trials, identity = _basis(root)
  verify(root)
  delivery = location(root)
  result = review(root, contract, proposal, trials, inputs(delivery), identity)
  if _basis(root)[-1] != identity:
    raise ValueError("复核期间输入或验收版本发生变化")
  _ensure_current(root, read(delivery / "build/build.json"))
  return result


def export(result, directory, *, replaying, markdown=None):
  if directory.is_symlink():
    raise ValueError("校审路径不得为符号链接")
  if not replaying and directory.exists():
    raise ValueError("输出目录已存在，请指定新目录或复核原目录")
  with TemporaryDirectory(dir=directory.parent if not replaying else None) as tmp:
    work = Path(tmp) / "review"
    for name, obj in result.items():
      write_json(work / (name + ".json"), obj)
    if markdown is not None:
      (work / "review.md").write_text(markdown, encoding="utf-8")
    if not replaying:
      work.rename(directory)
      return
    expected = {p.name: file_digest(p) for p in work.iterdir()}
    if {f.name for f in directory.iterdir()} != expected.keys() or any(
      (directory / f).is_symlink() or not (directory / f).is_file() or file_digest(directory / f) != digest
      for f, digest in expected.items()
    ):
      raise ValueError("校审结果已过期或被改写，不能沿用")


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("-p", "--project", default=DEFAULT_PROJECT, type=Path)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--output", type=Path)
  mode.add_argument("--verify", type=Path)
  args = parser.parse_args()
  try:
    result = replay(args.project)
    directory = args.output or args.verify
    if args.output:
      directory.parent.mkdir(parents=True, exist_ok=True)
    export(result, directory, replaying=bool(args.verify))
  except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, ProjectError) as exc:
    print(
      json.dumps({"status": "error", "engineering_release": False, "error": str(exc)}, ensure_ascii=False),
      file=sys.stderr,
    )
    return 2
  summary = result["summary"]
  print(json.dumps({**summary, "directory": str(directory), "replay": "identical" if args.verify else "created"}))
  return {"pass": 0, "fail": 1, "indeterminate": 3}[summary["status"]]


if __name__ == "__main__":
  raise SystemExit(main())
