"""Read pinned archives as data. Identity and provenance are kept outside the engineering problem."""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit
import re
import sys
import tarfile
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from intake import checked_name, digest, encode, file_sha  # noqa:E402


def require(ok, why):
  if not ok:
    raise ValueError(why)


def identity(name):
  return "".join(c for c in unicodedata.normalize("NFKC", name).casefold() if c.isalnum())


def site(link):
  try:
    u = urlsplit(link.strip())
    if u.scheme not in {"https", "http"} or not u.hostname:
      return ""
    host = u.hostname.removeprefix("www.")
    if host in {"github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "gitee.com"}:
      owner = u.path.strip("/").split("/")[0].casefold()
      if not owner:
        return ""
      return host + "/" + owner
    return host
  except ValueError:
    return ""


def records(raw):
  """Retain the exact header and the bytes forming each logical CSV row, including multiline cells."""
  text = raw.decode("utf-8")
  # splitlines() also treats vertical tabs and Unicode paragraph breaks as separators.
  lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)", text)
  if lines and not lines[-1]:
    lines.pop()
  source = csv.reader(lines, strict=True)
  columns = next(source)
  columns[0] = columns[0].removeprefix("\ufeff")
  require(len(columns) == len(set(columns)) and all(columns), "Unusable header")
  last = source.line_num
  head = "".join(lines[:last])
  for row in source:
    a = last
    last = source.line_num
    if not row:
      continue
    body = (head + "".join(lines[a:last])).encode()
    yield a + 1, last, body, dict(zip(columns, row))


def selection(archive, config):
  require(file_sha(archive) == config["digest"], "Archive digest does not match the registered source")
  result = {}
  targets = [re.compile(x[k]) for x in config["members"] for k in ("path", "attachments") if k in x]
  limit = 0
  prefix = config["repository"].split("/")[-1] + "-" + config["revision"] + "/"
  with tarfile.open(archive, "r|gz", bufsize=2**20) as pack:
    for info in pack:
      if info.isdir():
        continue
      require(info.name.startswith(prefix), "Unregistered archive root")
      relative = info.name.removeprefix(prefix)
      if not any(p.fullmatch(relative) for p in targets):
        continue
      checked_name(relative)
      require(
        info.isfile() and not info.issparse() and relative not in result and 0 <= info.size <= 64 * 1024**2,
        "Untrusted member",
      )
      limit += info.size
      require(limit <= 1024**3 and len(result) < 100000, "Selection exceeds budget")
      data = pack.extractfile(info).read()
      require(len(data) == info.size, "Short read")
      result[relative] = data
  return result


def content(raw, spec, prefix):
  """Produce original submissions and their grouping keys using only registration fields."""
  index = defaultdict(list)
  if "attachments" in spec:
    for path in sorted(raw):
      m = re.fullmatch(spec["attachments"], path)
      if m:
        index[m[1].casefold()].append(path)
  for path, body in sorted(raw.items()):
    m = re.fullmatch(spec["path"], path)
    if not m:
      continue
    info = dict(archive=prefix, member=path, kind=spec["kind"], seal=digest(body))
    if "group" in spec:
      owner = m[spec["group"]].casefold()
      yield info, [prefix + "/group/" + owner], {path: body}
      continue
    for first, last, entry, props in records(body):
      names = {identity(props.get(n, "")) for n in spec["names"]} - {""}
      hosts = {site(props.get(n, "")) for n in spec["links"]} - {""}
      join = ["name/" + s for s in names] + ["site/" + s for s in hosts]
      extra = index.get(props.get(spec.get("key"), "").casefold(), ())
      yield dict(info, lines=[first, last]), join, {path: entry, **{k: raw[k] for k in extra}}


def components(groups):
  parent = {k: k for k in groups}

  def find(k):
    while parent[k] != k:
      parent[k] = parent[parent[k]]
      k = parent[k]
    return k

  seen = {}
  for key, names in sorted(groups.items()):
    for nick in sorted(set(names)):
      base = seen.setdefault(nick, key)
      parent[find(key)] = find(base)
  members = defaultdict(list)
  for k in sorted(groups):
    members[find(k)].append(k)
  return list(members.values())


def partition(entries, seed):
  result = {}
  for part in components({k: d["join"] for k, d in entries.items()}):
    group = digest(encode(sorted(entries[k]["location"] for k in part)))
    allocation = digest((seed + group).encode())
    u = int(allocation[7:9], 16)
    stage = "dev" if u < 128 else "first" if u < 192 else "second"
    for k in part:
      result[k] = (stage, group)
  require(set(entries) == set(result), "Partition lost input")
  return result


def prepare(archive, config, write_to=None):
  rows = {}
  unmatched = {}
  for handle, policy in sorted(config["archives"].items()):
    raw = selection(archive / (handle + ".tgz"), policy)
    unassigned = set(raw)
    for spec in policy["members"]:
      count = 0
      for info, join, files in content(raw, spec, handle):
        loc = [handle, info["member"], info.get("lines", [])]
        key = "U" + digest(encode(loc))[7:27].upper()
        require(key not in rows, "Source identity collision")
        manifest = {}
        for j, (path, blob) in enumerate(files.items()):
          ext = Path(path).suffix.casefold()
          require(re.fullmatch(r"\.[0-9a-z]{1,16}", ext), "Unsupported suffix")
          member = f"f{j:03}{ext}"
          value = digest(blob)
          manifest[member] = dict(member=path, bytes=len(blob), sha=value)
          join.append("raw/" + value)
          unassigned.discard(path)
          if write_to:
            write_to(key, member, blob)
        rows[key] = dict(source=info, location=loc, files=manifest, join=sorted(set(join)))
        count += 1
      require(count > 0, "Empty collection")
    unmatched[handle] = {p: digest(raw[p]) for p in sorted(unassigned)}
  groups = partition(rows, config["seed"])
  result = {}
  for phase in ("dev", "first", "second"):
    keys = sorted(k for k in rows if groups[k][0] == phase)
    for rank, k in enumerate(keys):
      row = rows[k]
      row.pop("location")
      ids = row.pop("join")
      result[k] = dict(
        row,
        phase=phase,
        group=groups[k][1],
        connection=digest(encode(ids)),
        batch=f"{phase}-{rank // config['max_groups']:03}",
      )
  return result, unmatched
