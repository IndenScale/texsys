"""Extract hosts, public paths and source byte coordinates. No network or code execution."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit, unquote
import json
import re
import sys
import tarfile
import tomllib
import yaml

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
FACTORY = LAB.parents[1] / "tools/environment_factory"
sys.path.insert(0, str(FACTORY))
from intake import encode, digest, file_sha  # noqa:E402

REPO = re.compile(
  rb"(?<![a-z0-9.-])https?://(?:www\.)?github\.com/([a-z0-9-]{1,39})/([a-z0-9_.-]{1,100})(?=[/?#\s\"'\x60<>,;:)\]}]|$)",
  re.I,
)
URL = re.compile(r"https://[^\s)\]>]+")


def check(ok, why):
  if not ok:
    raise ValueError(why)


def read(path):
  return json.loads(path.read_bytes())


def sign(path, doc):
  path.parent.mkdir(exist_ok=True, parents=True)
  blob = encode(doc) + b"\n"
  if not path.exists():
    with path.open("xb") as f:
      f.write(blob)
  check(file_sha(path) == digest(blob), "Unexpected evidence replacement")
  return digest(blob)


def known():
  inventory = {
    p: read(LAB / p)
    for p in ["sources.json", "native/sources.json", "evidence/transfer-10/pool.json", "evidence/transfer-11/pool.json"]
  }
  seen = {row["repo"] for row in inventory["sources.json"]["archives"].values()}
  seen.update(row["repo"] for row in inventory["native/sources.json"]["subjects"].values() if row.get("repo"))
  seen.add(inventory["evidence/transfer-10/pool.json"]["repository"])
  seen.update(row["repository"] for row in inventory["evidence/transfer-11/pool.json"]["records"].values())
  return {s.lower() for s in seen}, {k: file_sha(LAB / k) for k in inventory}


def references(raw):
  for m in REPO.finditer(raw):
    owner = m[1].decode().lower()
    repo = m[2].decode().lower().rstrip(".").removesuffix(".git")
    if (
      owner
      in (
        "topics",
        "organizations",
        "settings",
        "search",
        "login",
        "users",
        "orgs",
        "marketplace",
        "features",
        "sponsors",
      )
      or not repo
      or repo in {".", ".."}
    ):
      continue
    yield owner + "/" + repo, m.span()


def libraries(w, config):
  sources = defaultdict(list)
  manifest = {}
  for key, doc in sorted(config["lists"].items()):
    pack = w / "raw" / (key + ".tgz")
    check(file_sha(pack) == "sha256:" + doc["sha256"], "Different project index")
    with tarfile.open(pack) as t:
      for path in doc["files"]:
        k = doc["repo"].split("/")[-1] + "-" + doc["revision"] + "/" + path
        member = t.getmember(k)
        check(member.isfile() and member.size < 8 * 1024**2, "Missing bounded index")
        data = t.extractfile(member).read()
        manifest[key + "/" + path] = digest(data)
        for code, loc in references(data):
          sources[code].append([key + "/" + path, *loc])
  return sources, manifest


def link_info(url):
  try:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or not parts.path.lower().endswith(".pdf"):
      return None
    path = parts.path
    dec = unquote(path, errors="strict")
    if not all(
      (
        not parts.query,
        not parts.username,
        not parts.password,
        parts.port is None,
        parts.netloc.lower() == parts.hostname,
        0 < len(path) <= 1800,
        path.startswith("/"),
        "//" not in path,
        re.fullmatch(r"/[a-zA-Z0-9._~/+%(),:@-]+", path),
        not set(dec.split("/")) & {".", ".."},
        not set(dec) & set("\\?#%"),
        all(32 <= ord(c) != 127 for c in dec),
      )
    ):
      return ("unsupported_pdf_url", None)
    return parts.hostname, "https://" + parts.hostname + path
  except (ValueError, UnicodeError):
    return ("invalid_pdf_url", None)


def parents(w, config, sources):
  prior = w.parent / "panel31"
  check(file_sha(prior / "index.json") == config["index"], "Unexpected prior")
  orig = read(prior / "index.json")["entries"]
  attachments = defaultdict(list)
  encountered = defaultdict(set)
  target = {}
  failures = Counter()
  for phase, pin in config["prior"].items():
    file = prior / ("group-" + phase + ".json")
    check(file_sha(file) == pin, "Earlier declarations changed")
    for key, member in read(file)["members"].items():
      entry = orig[key]
      role = member["kind"]
      name = next(n for n in entry["files"] if n.startswith("f000."))
      doc = prior / "originals" / entry["batch"] / key / name
      if role == "device" and member["facts"].get("parts_half_u", 0) <= 0:
        continue
      check(file_sha(doc) == entry["files"][name]["sha"], "Source mismatch")
      data = doc.read_bytes()
      if role not in ("device", "rack"):
        for code, loc in references(data):
          sources[code].append(["prior/" + key, *loc])
        continue
      props = yaml.load(data, Loader=yaml.CSafeLoader)
      links = set()
      issues = []
      for token in sorted(set(URL.findall(str(props.get("comments", ""))))):
        item = link_info(token)
        if not item:
          continue
        host, link = item
        if not link:
          issues.append(host)
          failures[host] += 1
        else:
          encountered[host].add(key)
          if host not in config["hosts"]:
            issues.append("outside_host_list")
            failures["outside_host_list"] += 1
          else:
            links.add(link)
      target[key] = dict(
        vendor=entry["source"]["member"].split("/")[1].casefold(),
        kind=role,
        source=digest(data),
        urls=sorted(links),
        issues=issues,
      )
      for url in sorted(links):
        attachments[url].append(key)
  active = [host for host in config["hosts"] if len(encountered[host]) >= 10]
  picked = {url: keys for url, keys in attachments.items() if urlsplit(url).hostname in active}
  for row in target.values():
    if set(row["urls"]) - picked.keys():
      row["issues"].append("small_volume")
    row["urls"] = [item for item in row["urls"] if item in picked]
  return target, picked, {k: len(v) for k, v in encountered.items() if k in config["hosts"]}, dict(failures)


def index(w):
  cfg = tomllib.loads((HERE / "indexes.toml").read_text())
  check(file_sha(HERE / "protocol.md") == cfg["protocol"], "Plan changed")
  projects, manifest = libraries(w, cfg)
  population, documents, hosts, failures = parents(w, cfg, projects)
  old, previous = known()
  codes = {p: dict(locations=rows, prior=p in old, owner=p.split("/")[0]) for p, rows in projects.items()}
  return dict(
    format="texsys.linked-sources/1",
    config=cfg,
    program=file_sha(Path(__file__)),
    policy=file_sha(HERE / "indexes.toml"),
    helper=file_sha(FACTORY / "intake.py"),
    lock=file_sha(FACTORY / "time_series/uv.lock"),
    previous=previous,
    manifest=manifest,
    projects=codes,
    members=population,
    documents=documents,
    hosts=hosts,
    skipped=failures,
  )


def verify(w, pin):
  path = w / "selection.json"
  check(file_sha(path) == pin, "Unregistered links")
  data = read(path)
  check(
    data["program"] == file_sha(Path(__file__))
    and data["policy"] == file_sha(HERE / "indexes.toml")
    and file_sha(HERE / "protocol.md") == data["config"]["protocol"],
    "Source registry changed",
  )
  return data


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  args = parser.parse_args()
  a = index(args.home.resolve())
  print(
    len(a["projects"]),
    len({v["owner"] for v in a["projects"].values()}),
    sum(v["prior"] for v in a["projects"].values()),
  )
  print(
    Counter((v["kind"], bool(v["urls"])) for v in a["members"].values()), len(a["documents"]), a["hosts"], a["skipped"]
  )
  print(sign(args.home / "selection.json", a))
