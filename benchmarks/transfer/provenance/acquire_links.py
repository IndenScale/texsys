"""Fetch the registered public archives and static PDFs without downloading transitive URLs."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from register_links import check, verify, read, sign, file_sha, digest, link_info  # noqa:E402

SELECTION = "sha256:fb2928057029fcff37a75acaed5b5e685a905af2728020a279f147eb576d7644"
KINDS = ("projects", "documents")
schedule = Lock()
previous = defaultdict(float)


def pace(host, delay):
  with schedule:
    when = max(monotonic(), previous[host] + delay)
    previous[host] = when
  if when > monotonic():
    sleep(max(0, when - monotonic()))


def revision(repo, dest):
  check(re.fullmatch(r"[a-z0-9-]{1,39}/[a-z0-9._-]{1,100}", repo), "Invalid project key")
  url = "https://github.com/" + repo + ".git"
  env = dict(
    PATH=os.environ["PATH"],
    HOME=str(dest),
    GIT_TERMINAL_PROMPT="0",
    GIT_CONFIG_NOSYSTEM="1",
    GIT_CONFIG_GLOBAL=os.devnull,
    GIT_ALLOW_PROTOCOL="https",
    LC_ALL="C",
  )
  for k in ("http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
    if os.environ.get(k):
      env[k] = os.environ[k]
  cmd = ["git", "-c", "credential.helper=", "-c", "http.followRedirects=false", "ls-remote", "--exit-code", url, "HEAD"]
  for i in (1, 2):
    pace("github.com", 0.8)
    try:
      p = subprocess.run(cmd, cwd=dest, env=env, capture_output=True, timeout=35)
    except subprocess.TimeoutExpired:
      if i == 1:
        continue
      return None, "index_timeout"
    m = re.fullmatch(rb"([0-9a-f]{40})\s+HEAD\s*", p.stdout)
    if not p.returncode and m:
      return m[1].decode(), "ok"
    if any(k in p.stderr for k in (b"disabled", b"not found", b"403", b"429", b"redirect")):
      break
  return None, "no_public_head"


def static(url, target, limit, magic):
  events = []
  for trial in range(2):
    host = urlsplit(url).hostname
    pace(host, 0.9 if host == "codeload.github.com" else 1.5)
    cmd = [
      "curl",
      "-q",
      "--silent",
      "--show-error",
      "--globoff",
      "--proto",
      "=https",
      "--fail",
      "--max-filesize",
      str(limit),
      "--connect-timeout",
      "16",
      "--max-time",
      "150",
      "--output",
      str(target),
      "--write-out",
      "%{response_code}",
      "--url",
      url,
    ]
    res = subprocess.run(cmd, capture_output=True, cwd=target.parent)
    status = int(res.stdout) if res.stdout.isdigit() else 0
    events.append([res.returncode, status])
    if res.returncode == 0 and status == 200:
      if target.stat().st_size > limit:
        return "size_limit", events
      with target.open("rb") as f:
        header = f.read(64)
      return ("acquired" if header.lstrip().startswith(magic) else "unexpected_content"), events
    if res.returncode == 63:
      return "size_limit", events
    if 300 <= status < 500 or status in (501, 505):
      return "http_" + str(status), events
    if trial == 0:
      sleep(2)
  return ("http_" + str(status) if status else "transport"), events


def location(w, kind, key):
  folder = w / "collection" / kind
  name = digest(key.encode())[7:]
  return folder / (name + ".json"), folder / (name + (".pdf" if kind == "documents" else ".tgz"))


def checked(w, kind, key):
  path, blob = location(w, kind, key)
  item = read(path)
  check(
    item["key"] == key
    and item["kind"] == kind
    and item["selection"] == SELECTION
    and item["reader"] == file_sha(Path(__file__)),
    "Wrong identity",
  )
  if item["status"] == "acquired":
    check(file_sha(blob) == item["sha"] and blob.stat().st_size == item["bytes"], "Changed acquisition")
  else:
    check(not blob.exists(), "Unexpected material")
  return item


def acquire(w, kind, key, whitelist):
  record, blob = location(w, kind, key)
  if record.exists():
    return checked(w, kind, key)
  t = monotonic()
  info = dict(
    key=key,
    kind=kind,
    selection=SELECTION,
    reader=file_sha(Path(__file__)),
    utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
  )
  with TemporaryDirectory(dir=w) as home:
    root = Path(home)
    if kind == "documents":
      host, url = link_info(key)
      check(key == url and host in whitelist, "Forbidden destination")
      magic = b"%PDF-"
      limit = 32 * 1024**2
    else:
      rev, status = revision(key, root)
      info.update(status=status, revision=rev)
      url = "https://codeload.github.com/" + key + "/tar.gz/" + rev if rev else None
      magic = b"\x1f\x8b"
      limit = 64 * 1024**2
    if url:
      target = root / "download"
      result, events = static(url, target, limit, magic)
      info.update(status=result, events=events)
      if result == "acquired":
        info.update(sha=file_sha(target), bytes=target.stat().st_size)
        check(not blob.exists(), "Unregistered prior material")
        target.rename(blob)
  info.update(seconds=round(monotonic() - t, 5))
  sign(record, info)
  return checked(w, kind, key)


def main(w, kind):
  index = verify(w, SELECTION)
  plan = sorted(index[kind], key=lambda key: digest(key.encode()))
  (w / "collection" / kind).mkdir(exist_ok=True, parents=True)
  started = monotonic()
  results = {}
  counts = Counter()
  with ThreadPoolExecutor(4) as executor:
    jobs = {executor.submit(acquire, w, kind, key, index["config"]["hosts"]): key for key in plan}
    for future in as_completed(jobs):
      key = jobs[future]
      value = future.result()
      results[key] = value
      counts[value["status"]] += 1
      if len(results) % 20 == 0:
        print(len(results), len(plan), dict(counts), round(monotonic() - started, 2), flush=True)
  check(results.keys() == index[kind].keys(), "Lost a source")
  value = dict(selection=SELECTION, program=file_sha(Path(__file__)), kind=kind, summary=dict(counts), items=results)
  print(sign(w / (kind + ".json"), value), dict(counts), round(monotonic() - started, 2), flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("kind", choices=KINDS)
  args = parser.parse_args()
  main(args.home.resolve(), args.kind)
