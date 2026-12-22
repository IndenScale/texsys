"""Version-pinned public KiCad inputs. A ranked repository is a sample even if retrieval fails."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urlsplit

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
ORIGIN = "https://pcbkit.io"
TOPICS = {"M": "mechanical-keyboard", "N": "keyboards"}
MAX_SIZE = 48 * 1024 * 1024


def seal(raw):
  return "sha256:" + sha256(raw).hexdigest()


def get(url, target, limit=MAX_SIZE):
  if target.is_file():
    if target.is_symlink() or target.stat().st_size > limit:
      raise ValueError("invalid cache")
    return target.read_bytes()
  target.parent.mkdir(parents=True, exist_ok=True)
  with TemporaryDirectory(dir=target.parent) as dir:
    p = Path(dir) / "download"
    proc = subprocess.run(
      [
        "curl",
        "--proto",
        "=https",
        "--connect-timeout",
        "10",
        "--max-time",
        "60",
        "--max-filesize",
        str(limit),
        "--fail",
        "--silent",
        "--show-error",
        "--retry",
        "1",
        "--write-out",
        "%{response_code}",
        url,
        "--output",
        str(p),
      ],
      capture_output=True,
      timeout=145,
    )
    if proc.returncode or proc.stdout != b"200":
      raise ValueError(f"http_{proc.stdout.decode('ascii', 'replace')}_curl_{proc.returncode}")
    if not p.is_file() or p.stat().st_size > limit:
      raise ValueError("too_large")
    data = p.read_bytes()
    if not data:
      raise ValueError("empty")
    p.rename(target)
    return data


def selected(root):
  seen = set()
  sample = {}
  indexes = {}
  for group, topic in TOPICS.items():
    src = ORIGIN + "/boards/topic/" + topic
    html = get(src, root / "indices" / (topic + ".html"), 4 * 1024 * 1024)
    rows = BeautifulSoup(html, "lxml").select("h2 a[href]")
    if not rows:
      raise ValueError("empty index")
    indexes[topic] = {"url": src, "sha256": seal(html), "entries": len(rows), "repeats": []}
    n = 0
    for rank, tag in enumerate(rows, 1):
      path = tag["href"]
      if not re.fullmatch(r"/boards/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", path):
        raise ValueError("index changed")
      repo = path.removeprefix("/boards/")
      if any(part in {".", ".."} for part in repo.split("/")):
        raise ValueError("bad path")
      if repo.casefold() in seen:
        indexes[topic]["repeats"].append(repo)
        continue
      n += 1
      seen.add(repo.casefold())
      sample[f"{group}{n:02d}"] = {
        "label": tag.get_text(" ", strip=True),
        "repo": repo,
        "rank": rank,
        "topic": topic,
        "catalog": ORIGIN + path,
      }
  return indexes, sample


def board_url(raw, repo):
  for node in BeautifulSoup(raw, "lxml").select("a[href]"):
    url = node["href"]
    parsed = urlsplit(url)
    if (
      parsed.scheme != "https"
      or parsed.netloc not in ("raw.githubusercontent.com", "github.com")
      or parsed.query
      or parsed.fragment
    ):
      continue
    path = unquote(parsed.path)
    if parsed.netloc == "github.com":
      if not path.startswith("/" + repo + "/blob/"):
        continue
      path = "/" + repo + "/" + path[len(repo) + 7 :]
    if not path.startswith("/" + repo + "/") or any(v in {"", ".", ".."} for v in path[1:].split("/")):
      continue
    if any(ord(c) < 32 or c == "\\" for c in path):
      continue
    if re.fullmatch(r"[a-f0-9]{40}/.+\.kicad_pcb", path[len(repo) + 2 :]):
      return "https://raw.githubusercontent.com" + quote(path, safe="/")
  raise ValueError("no_immutable_board_link")


def retrieve(root, key, item):
  try:
    article = get(item["catalog"], root / "catalog" / (key + ".html"), 5 * 1024 * 1024)
    item["catalog_digest"] = seal(article)
    item["origin"] = board_url(article, item["repo"])
    data = get(item["origin"], root / "boards" / (key + ".kicad_pcb"))
    item.update(seal=seal(data), size=len(data))
    if not data.lstrip().startswith(b"(kicad_pcb"):
      raise ValueError("not_a_board")
    item["status"] = "acquired"
  except (ValueError, OSError, subprocess.TimeoutExpired) as e:
    item["status"] = "unavailable"
    item["reason"] = str(e) if isinstance(e, ValueError) else type(e).__name__
  return key, item


def gather(root):
  catalogs, sample = selected(root)

  def fetch(key):
    return retrieve(root, key, sample[key])

  with ThreadPoolExecutor(max_workers=3) as workers:
    data = dict(workers.map(fetch, sample))
  return {
    "format": "texsys.native.sources/1",
    "protocol": seal((HERE / "protocol.md").read_bytes()),
    "collector": seal(Path(__file__).read_bytes()),
    "indices": catalogs,
    "subjects": data,
  }


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--verify", action="store_true")
  a = p.parse_args()
  doc = gather(a.root)
  if a.verify:
    if doc != json.loads(a.out.read_bytes()):
      raise ValueError("New raw material differs from frozen cohort")
  else:
    with a.out.open("x") as f:
      json.dump(doc, f, indent=2, sort_keys=True, ensure_ascii=False)
      f.write("\n")
  print(len(doc["subjects"]), sum(item["status"] == "acquired" for item in doc["subjects"].values()))
