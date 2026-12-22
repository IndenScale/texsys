"""Freeze the experiment without parsing held-out materials, logs or declarations."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
LIB = HERE.parents[2] / "tools/environment_factory/optimality"
sys.path[:0] = [str(HERE.parent / "mixed"), str(LIB)]
import history  # noqa:E402
import overlay  # noqa:E402
from history import st  # noqa:E402
from study import check, file_sha, read, save  # noqa:E402

ENGINE = "sha256:8525bfb4c4660599905ec3036c6141905223226f58e8e3d7185930a9fa9c21a5"
INCOMING = "sha256:c50c54d36c63d88fbc03348fe3b9fd163de0a7f8c055a84d2f5646c554d956c6"
ORIGINAL = "sha256:27d4f8921e8e01fb6f7f208f47fd1217847b379a97f9c980289c245e0e46f01e"
EXPOSURE = "sha256:a6c19f164fb441c101edffdb730b6353bd14a179dbad8501bc33b8f1ee0d0fcd"
ACTIONS = "sha256:67fa0a20f55a755eae9d7201d567681e639750fd416b67d0b441387ec3fac3b4"
FROZEN = {
  "panel/selection.json": INCOMING,
  "before/receipt.json": ORIGINAL,
  "first.json": "sha256:674ddd064d03685ecb158c52722a3fa4e2aae20cce1595ab89a33601f3adcc04",
  "cold.json": "sha256:8b9c03d909998ccf38c80fafb8f8edd0b99183dd2c6749126e515e75adcc2d4b",
  "initial.json": "sha256:b3543dd37d6fee5ea5623ed1cfc2d6c3fdbb8c8ff752d20037f099d0cf6a1b19",
  "revised.json": "sha256:08add02a0a592b3a7e8a95cec86c3fbcedc24961ed969d15e8cae160ec3e04ae",
  "full-proof.json": "sha256:9383bfd218cbe29143b56e48cbae64e374f982d8eb5b93db465e7b6648205fbb",
  "exercise.json": "sha256:9b0cea3fc78ac5e80553faf150b423557ae2f7a8d6da132fe7326f6c3f81dd6d",
  "earlier-a.json": "sha256:cbb50baa3ee4de4b05aa9171827776c35be3b584c77b1842536e5d332b9b09d2",
  "earlier-repeat-a.json": "sha256:cbb50baa3ee4de4b05aa9171827776c35be3b584c77b1842536e5d332b9b09d2",
  "dev-a/receipt.json": "sha256:779130879938437cdbf9fe9af52d35bbf0e5c7f0e6166438605c56c56ffa7d15",
  "previous-a/receipt.json": "sha256:9e91298c9b50a6ffd6ab95a1cac44c406220738b1abac2119eba844c67370ca5",
}
OLD = {
  "blinded.json": history.REG,
  "panel/pool.json": st.PANEL,
  "precedents.json": EXPOSURE,
  "first-report.json": history.SOURCES["first"][1],
  "review-01/actions.json": ACTIONS,
  "prior/report.json": "sha256:b895e86a6d426611e202a3fc2031dce7d30a8b5b425df1a4008e93f78f9e85ce",
}
FORMAT = "texsys.optimality.preregistration/1"


def policy(home):
  older = home.parent / "mixed18"
  for folder, checks in [(home, FROZEN), (older, OLD)]:
    for filename, d in checks.items():
      check(file_sha(folder / filename) == d, "Prior data differ " + filename)
  compiler = overlay.version()
  check(overlay.digest(compiler) == ENGINE and compiler["source"] == st.REVISION, "Compiler not frozen")
  scripts = [
    HERE / n
    for n in (
      "collection.py",
      "method.md",
      "protocol.md",
      "registration.py",
      "inventory.py",
      "backtest.py",
      "exercise.py",
      "marginal.py",
    )
  ]
  scripts.extend(
    HERE.parent / "mixed" / n
    for n in (
      "study.py",
      "history.py",
      "model.py",
      "fixed.py",
      "review.py",
      "qualification.py",
      "offline.py",
      "jobs.py",
      "transfer.md",
    )
  )
  scripts.extend(HERE.parent / n for n in ("visible_model.py", "reuse.py", "quality.py"))
  scripts.append(LIB / "test_attainment.py")
  return dict(
    format=FORMAT,
    engine=ENGINE,
    earlier=OLD,
    inputs=FROZEN,
    compiler=compiler,
    programs={str(s.relative_to(HERE.parents[2])): file_sha(s) for s in scripts},
    model=dict(model="Qwen4-35B-A3B-oQ8e", turns=3, tokens=3072, temperature=0),
    families=sorted(overlay.attainment.SUPPORTED),
    product_release=False,
  )


def verify(home, seal):
  file = home / "registration.json"
  check(seal and file_sha(file) == seal and read(file) == policy(home), "Experimental registration changed")


def register(home):
  plan = policy(home)
  prior = home.parent / "mixed18"
  for dataset, original, tag in [("dev", "r1", "dev-a"), ("reserve", "first", "previous-a")]:
    result, _, before = overlay.original(
      prior / "panel/raw" / dataset, prior / original, home / tag, FROZEN[tag + "/receipt.json"]
    )
    check(
      result["summary"]["all_input_contracts"] == len(before["tasks"]) and result["summary"]["incomplete"] == 0,
      "Incomplete regression",
    )
  earlier = read(home / "earlier-a.json")
  check(
    earlier["compiler"] == plan["compiler"]
    and not earlier["missing"]
    and earlier["method"] == file_sha(HERE / "backtest.py"),
    "Incomplete earlier backtest",
  )
  for item in earlier["runs"].values():
    check(file_sha(home / "earlier-a" / item["path"]) == item["receipt"], "Changed earlier result")
  check(
    read(home / "exercise.json")["method"] == file_sha(HERE / "exercise.py")
    and read(prior / "review-01/actions.json")["method"] == file_sha(HERE.parent / "mixed/review.py"),
    "Procedure changed",
  )
  check(plan == policy(home), "Study changed")
  print(save(home / "registration.json", plan))


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  register(parser.parse_args().home.resolve())
