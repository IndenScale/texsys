"""Run and independently reconcile multi-reward Harbor trials on a pinned offline delivery."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from campaign import images, invoke  # noqa: E402
from publish import ROOT, require, file_digest, fingerprint, inventory, load, put  # noqa: E402
from audit import controls  # noqa: E402
from intake import encode  # noqa: E402


def local_check(task, public, candidate):
  """Start a new minimal runtime for each trial so the lab's numeric libraries cannot satisfy a missing dependency."""
  path = task / ("environment/public" if public else "tests")
  with TemporaryDirectory() as tmp:
    directory = Path(tmp)
    design = directory / "design.json"
    if candidate is not None:
      design.write_bytes(encode(candidate))
    logs = directory / "review"
    cmd = [
      "uv",
      "run",
      "--locked",
      "--offline",
      "--project",
      str(ROOT / "benchmarks/engineering/runtime"),
      "python",
      "-B",
      str(path / "score.py"),
      "--candidate",
      str(design),
      "--logs",
      str(logs),
    ]
    env = {
      k: v
      for k, v in os.environ.items()
      if k not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_RUN_RECURSION_DEPTH", "PYTHONPATH", "PYTHONHOME"}
    }
    env.update(PYTHONPATH=str(path / "src"), PYTHONDONTWRITEBYTECODE="1")
    res = subprocess.run(cmd, cwd=directory, env=env, capture_output=True, text=True, timeout=40)
    require(res.returncode == 0, res.stderr[-550:])
    hard = load(logs / "checks.json")
    files = {p.name for p in logs.iterdir()}
    if public:
      require(
        files == {"checks.json", "reward.txt"} and int((logs / "reward.txt").read_text()) == hard["reward"],
        "Public reward drift",
      )
      return hard, None
    require(files == {"checks.json", "reward.json", "efficiency.json"}, "Incomplete reward channels")
    merit = load(logs / "efficiency.json")
    require(load(logs / "reward.json") == merit["rewards"], "Unexpected reward vector")
    return hard, merit


def payload(proposal, hard, merit):
  return dict(
    candidate=proposal, decision=hard["digest"], status=hard["status"], merit=merit["digest"], rewards=merit["rewards"]
  )


def verify_controls(tasks):
  def replay(spec):
    task, public, role, expected = spec
    hard, merit = local_check(task, public, expected["candidate"])
    require(
      hard["digest"] == expected["decision"] and hard["status"] == expected["status"],
      "Packaged status drift " + task.name + " " + role,
    )
    if merit is not None:
      require(
        merit["digest"] == expected["merit"] and merit["rewards"] == expected["rewards"], "Packaged quality drift"
      )
    return ("public" if public else "protected", hard["status"])

  counts = {"public": Counter(), "protected": Counter()}
  with ThreadPoolExecutor(max_workers=4) as pool:
    for side, outcome in pool.map(replay, tasks):
      counts[side][outcome] += 1
  return {k: dict(v) for k, v in counts.items()}


def prepare(path, tier, label, records, proofs, parents):
  """The replay receives the chosen candidate only. Model turns remain in the parent archive."""
  require(not path.exists(), "Replay directory exists")
  path.mkdir(parents=True)
  rows = []
  for key in sorted(records):
    task = tier / "tasks" / key
    record = records[key]
    report = proofs[key]
    item = dict(
      task=key,
      instruction=file_digest(task / "instruction.md"),
      record=file_digest(task / "environment/public/record.json"),
      turns=[],
      reward=report["reward"],
    )
    if record is not None:
      loc = path / key / "1"
      loc.mkdir(parents=True)
      (loc / "design.json").write_bytes(encode(record))
      put(loc / "checks.json", report)
      item.update(submission=1, turns=[dict(candidate=report["candidate"], status=report["status"])])
    rows.append(item)
  run = dict(
    format="texsys.derived-actions/1",
    manifest=file_digest(tier / "dataset.toml"),
    results=rows,
    model=label,
    parents=parents,
  )
  put(path / "run.json", run)
  controls(tier, path)
  return fingerprint(inventory(path))


def verified(memo, pin):
  require(file_digest(memo) == pin, "Unpinned campaign")
  info = load(memo)
  require(info["engine"] == engine(), "Trial runner changed")
  root = memo.parent
  for group, row in info["groups"].items():
    tier = root / "harbor" / group / "primary"
    require(row["dataset"] == fingerprint(inventory(tier)), group + " dataset drift")
    for k, seal in row["replays"].items():
      trace = root / "trials" / group / k / "trace"
      require(fingerprint(inventory(trace)) == seal, k + " replay drift")
      controls(tier, trace)
  return info


def engine():
  names = [HERE / n for n in ("enriched.py", "campaign.py", "audit.py", "publish.py", "publishing/uv.lock")]
  names.extend([ROOT / "benchmarks/engineering" / n for n in ("runtime/uv.lock", "replay.py")])
  return {str(p.relative_to(ROOT)): file_digest(p) for p in names}


def run(memo, pin, phase, n):
  info = verified(memo, pin)
  for group, meta in info["groups"].items():
    tier = memo.parent / "harbor" / group / "primary"
    folder = memo.parent / "trials" / group
    if phase == "images":
      print(group, images(tier, folder, min(n, 2)), flush=True)
      continue
    known = load(folder / "images.json")
    require(
      {k: v["image"] for k, v in known.items()}
      == {k: v["image"] for k, v in load(tier / "qa.json")["results"].items()},
      "Image drift",
    )
    for role in ["oracle", "nop", *meta["replays"]]:
      if phase in ["all", role]:
        base = folder if role in {"oracle", "nop"} else folder / role
        action = role if role in {"oracle", "nop"} else "replay"
        if (base / "jobs" / action).exists():
          print("Existing job will be validated", group, role, flush=True)
        else:
          invoke(tier, base, action, n)
  verified(memo, pin)


def single(path, kind, expected, actions):
  lock = load(path / "lock.json")
  result = load(path / "result.json")
  key = lock["task"]["name"]
  want = expected[key]
  occurrence = actions[key][kind]
  agent = kind if kind in {"oracle", "nop"} else "texsys-replay"
  require(
    result["task_name"].split("/")[-1] == key
    and result["trial_name"] == path.name
    and result["task_checksum"] == want["checksum"]
    and lock["task"]["digest"] == want["digest"],
    "Wrong task content",
  )
  require(
    result["agent_info"]["name"] == agent
    and result["reward_valid"] is True
    and not result["exception_info"]
    and result["finished_at"]
    and result["verifier_environment_mode"] == "separate"
    and lock["verifier"]["environment_mode"] == "separate"
    and not lock["verifier"]["disable"]
    and not lock["install_only"],
    "Invalid job boundary",
  )
  logs = path / "verifier"
  hard = load(logs / "checks.json")
  merit = load(logs / "efficiency.json")
  vector = load(logs / "reward.json")
  require(not (logs / "reward.txt").exists(), "Conflicting reward")
  require(
    fingerprint({k: v for k, v in hard.items() if k not in {"issues", "digest"}})
    == hard["digest"]
    == occurrence["decision"]
    and hard["contract"] == want["contract"]
    and not hard["product_release"]
    and hard["status"] == occurrence["status"]
    and hard["issues"] == [row for row in hard["checks"] if row["status"] != "pass"],
    "Wrong design or adjudication",
  )
  require(
    fingerprint({k: v for k, v in merit.items() if k != "digest"}) == merit["digest"] == occurrence["merit"]
    and merit["decision"] == hard["digest"]
    and merit["contract"] == want["contract"]
    and merit["status"] == hard["status"],
    "Corrupt merit evidence",
  )
  require(
    vector == merit["rewards"] == result["verifier_result"]["rewards"] == occurrence["rewards"]
    and vector["reward"] == hard["reward"] == int(hard["status"] == "pass")
    and bool(hard["reward"]) == merit["quality_available"],
    "Reward drift",
  )
  return key, dict(
    status=hard["status"],
    rewards=vector,
    decision=hard["digest"],
    merit=merit["digest"],
    candidate=hard["candidate"],
    quality=hard["quality"],
    trial=result["id"],
  )


def audit(memo, pin, output):
  info = verified(memo, pin)
  report = {}
  ids = set()
  for group, meta in info["groups"].items():
    tier = memo.parent / "harbor" / group / "primary"
    folder = memo.parent / "trials" / group
    actions = meta["actions"]
    summary = {}
    for role in ["oracle", "nop", *meta["replays"]]:
      standard = role in {"oracle", "nop"}
      trace = folder / (next(iter(meta["replays"])) if standard else role) / "trace"
      expected, _, _ = controls(tier, trace)
      jobs = (folder if standard else folder / role) / "jobs" / (role if standard else "replay")
      state = load(jobs / "result.json")
      totals = state["stats"]
      require(
        state["finished_at"]
        and state["n_total_trials"] == totals["n_completed_trials"] == len(actions)
        and not any(
          totals.get(k)
          for k in ("n_running_trials", "n_pending_trials", "n_errored_trials", "n_cancelled_trials", "n_retries")
        ),
        "Unfinished job",
      )
      rows = [single(p.parent, role, expected, actions) for p in sorted(jobs.glob("*/result.json"))]
      require(len(rows) == len(actions) and dict(rows).keys() == expected.keys() == actions.keys(), "Trial set changed")
      for key, item in rows:
        require(item["trial"] and item["trial"] not in ids, "Repeated trial identity")
        ids.add(item["trial"])
      summary[role] = dict(
        start=state["started_at"],
        end=state["finished_at"],
        count=len(rows),
        statuses=dict(Counter(x["status"] for _, x in rows)),
        passed=sum(x["rewards"]["reward"] for _, x in rows),
        at_bound=sum(x["rewards"]["at_bound"] for _, x in rows),
        results=dict(rows),
      )
    report[group] = summary
    print(group, [(k, v["passed"], v["at_bound"]) for k, v in summary.items()])
  require(not output.exists(), "Preserve completed trials")
  put(output, dict(format="texsys.evaluation.multichannel/1", pin=pin, trials=len(ids), groups=report))
  print(len(ids), file_digest(output))


if __name__ == "__main__":
  a = argparse.ArgumentParser(description=__doc__)
  a.add_argument("phase", choices=["images", "oracle", "nop", "direct", "program", "constant", "all", "audit"])
  a.add_argument("campaign", type=Path)
  a.add_argument("pin")
  a.add_argument("--workers", type=int, default=1)
  a.add_argument("--out", type=Path)
  p = a.parse_args()
  if p.phase == "audit":
    audit(p.campaign.resolve(), p.pin, p.out.resolve())
  else:
    run(p.campaign.resolve(), p.pin, p.phase, p.workers)
