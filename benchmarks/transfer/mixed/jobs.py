"""Re-use the official Podman campaign adapter with both scalar and certified reward channels."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import model  # noqa:E402
import campaign  # noqa:E402
from publish import inventory, fingerprint, load, file_digest, put, require  # noqa:E402
from audit import controls  # noqa:E402
import enriched  # noqa:E402

TRIAL = "sha256:95504402d8f408d3ccd2c775a8056d409b70087fa1679ea0820aaa18e69bf5a3"
ROLES = ("oracle", "nop", "constant", "direct", "program")


def sources(home):
  selected = model.releases(home)
  require(model.runner.active.fingerprint(selected) == TRIAL, "Selection changed")
  return selected["environments"]


def setup(home, base):
  records = {}
  for name, entry in sources(home).items():
    tier = home / "first/run/work" / entry["root"]
    qa = load(tier / "qa.json")["results"]
    require(
      entry["tasks"].keys() == qa.keys() and all(v["contract"] == qa[k]["contract"] for k, v in entry["tasks"].items()),
      "Task changed",
    )
    path = base / name
    path.mkdir(exist_ok=True, parents=True)
    if not (path / "images.json").exists():
      print(name, campaign.images(tier, path, 2), flush=True)
    registered = load(path / "images.json")
    require(
      {k: v["image"] for k, v in registered.items()} == {k: v["image"] for k, v in qa.items()}, "Image set changed"
    )
    records[name] = dict(
      root=entry["root"],
      dataset=fingerprint(inventory(tier)),
      instances=len(qa),
      certified=entry["certified"],
      images=file_digest(path / "images.json"),
    )
  return dict(
    format="texsys.portfolio.jobs/1",
    selection=TRIAL,
    batches=records,
    runner=file_digest(Path(__file__)),
    engine=enriched.engine(),
  )


def run(home, base, phase, expected, n):
  summary = base / "versions.json"
  if phase == "images":
    records = setup(home, base)
    if not summary.exists():
      put(summary, records)
    require(load(summary) == records, "Another campaign")
    print(file_digest(summary))
    return
  require(file_digest(summary) == expected and setup(home, base) == load(summary), "Unbound trial")
  for name, job in load(summary)["batches"].items():
    tier = home / "first/run/work" / job["root"]
    params = base / name
    role = phase
    if phase not in ("oracle", "nop"):
      params = params / phase
      role = "replay"
      state = base / "actions.json"
      pinned = load(state)
      require(
        pinned["versions"] == expected
        and fingerprint(inventory(params / "trace")) == pinned["batches"][name]["traces"][phase],
        "Unbound candidates",
      )
      controls(tier, params / "trace")
    if (params / "jobs" / role).exists():
      require((params / "jobs" / role / "result.json").is_file(), "Partial job")
      print(name, phase, "preserving earlier results for audit", flush=True)
    else:
      campaign.invoke(tier, params, role, n)
  require(file_digest(summary) == expected and setup(home, base) == load(summary), "Unbound trial")


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("base", type=Path)
  p.add_argument("phase", choices=["images", *ROLES])
  p.add_argument("--pin")
  p.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
  a = p.parse_args()
  run(a.home.resolve(), a.base.resolve(), a.phase, a.pin, a.jobs)
