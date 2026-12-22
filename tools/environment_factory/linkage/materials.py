"""Read bounded static design media from gzip-compressed tar streams. No original path becomes a local path."""

from __future__ import annotations
from collections import Counter, defaultdict
from hashlib import sha256
import gzip
from pathlib import Path, PurePosixPath
import sys
import tarfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from intake import digest, encode, file_sha  # noqa:E402

MAX_STREAM = 512 * 1024**2
MAX_MEMBERS = 60000
MAX_FILES = 4096
PHASES = ("dev", "first", "second")
SUFFIX = set(
  "kicad_pcb kicad_sch sch dxf step stp svg stl brep iges igs pdf dtsi dts overlay keymap json csv tsv yaml yml".split()
)
# Package manifests, dependency trees and CI definitions describe build systems.
EXCLUDED = set(
  "package.json package-lock.json bun.lockb pnpm-lock.yaml tsconfig.json jsconfig.json composer.json".split()
)
SKIP_DIRS = {".github", ".gitlab", ".vscode", ".idea", "node_modules", "__macosx", ".git"}
LICENSES = ("license", "licence", "copying", "notice")


class Bound(ValueError):
  pass


def require(ok, why):
  if not ok:
    raise ValueError(why)


class Capped:
  def __init__(self, reader, limit):
    self.limit = limit
    self.reader = reader
    self.received = 0

  def read(self, n):
    if n < 0:
      raise Bound("unlimited_read")
    result = self.reader.read(min(n, self.limit - self.received + 1))
    self.received += len(result)
    if self.received > self.limit:
      raise Bound("stream_limit")
    return result


def acceptable(path):
  if "\\" in path or any(ord(c) < 32 or ord(c) == 127 for c in path):
    return False
  if not 1 <= len(path) <= 2048 or path.startswith("/"):
    return False
  try:
    path.encode()
  except UnicodeError:
    return False
  parts = path.split("/")
  return 1 < len(parts) <= 80 and all(piece not in {"", ".", ".."} for piece in parts)


def projection(name, index, suffix):
  return ("D/" if "/" in name else "") + f"f{index:05d}." + suffix


def remember(reader, target, length, write):
  if not 0 <= length <= MAX_STREAM:
    raise Bound("member_size")
  h = sha256()
  if write:
    target.parent.mkdir(parents=True, exist_ok=True)
    out = target.open("xb")
  else:
    out = None
  try:
    remaining = length
    while remaining:
      chunk = reader.read(min(1024**2, remaining))
      if not chunk:
        raise Bound("short_member")
      h.update(chunk)
      remaining -= len(chunk)
      if out:
        out.write(chunk)
  finally:
    if out:
      out.close()
  seal = "sha256:" + h.hexdigest()
  if write:
    require(file_sha(target) == seal, "Changed during projection")
  return seal


def inspect(blob, dest=None, *, limit=MAX_STREAM, members=MAX_MEMBERS):
  found = {}
  licenses = []
  skipped = Counter()
  bases = set()
  seen = set()
  with gzip.open(blob, "rb") as raw:
    bounded = Capped(raw, limit)
    with tarfile.open(mode="r|", fileobj=bounded, bufsize=128 * 1024) as tf:
      for index, member in enumerate(tf):
        if index >= members:
          raise Bound("member_limit")
        if not member.isfile() or member.issparse():
          skipped["non_regular"] += 1
          continue
        if not acceptable(member.name):
          skipped["unsafe_path"] += 1
          continue
        top, name = member.name.split("/", 1)
        bases.add(top)
        if len(bases) > 1:
          raise Bound("multiple_roots")
        if name in seen:
          raise Bound("ambiguous_member")
        seen.add(name)
        loc = PurePosixPath(name.casefold())
        suffix = loc.suffix.lstrip(".")
        notice = loc.name.startswith(LICENSES)
        if not notice and (suffix not in SUFFIX or loc.name in EXCLUDED or SKIP_DIRS.intersection(loc.parts[:-1])):
          skipped["outside"] += 1
          continue
        if not member.size:
          skipped["zero_length"] += 1
          continue
        if len(found) >= MAX_FILES and not notice:
          raise Bound("file_limit")
        alias = projection(name, len(found), suffix) if not notice else None
        with tf.extractfile(member) as doc:
          target = dest / alias if dest is not None and alias else None
          sha = remember(doc, target, member.size, target is not None)
        meta = dict(member=name, sha=sha, bytes=member.size)
        if notice:
          licenses.append(meta)
        else:
          found[alias] = meta
    # Verify the gzip trailer and limit padding and concatenated streams too.
    while bounded.read(1024**2):
      pass
  return dict(status="projected" if found else "no_media", files=found, licenses=licenses, skipped=dict(skipped))


def examine(blob, kind, dest=None):
  if kind == "documents":
    size = blob.stat().st_size
    with blob.open("rb") as reader:
      sha = remember(reader, dest / "f00000.pdf" if dest is not None else None, size, dest is not None)
    return dict(
      status="projected", files={"f00000.pdf": dict(member=None, sha=sha, bytes=size)}, licenses=[], skipped={}
    )
  require(kind == "projects", "Unexpected source kind")
  try:
    return inspect(blob, dest)
  except (Bound, tarfile.TarError, gzip.BadGzipFile, EOFError, zlib.error) as e:
    if dest is not None:
      raise
    return dict(
      status="indeterminate",
      reason=str(e) if isinstance(e, Bound) else "archive_error",
      files={},
      licenses=[],
      skipped={},
    )


def unit(key):
  return "U" + digest(key.encode())[7:31].upper()


def phase(names):
  seed = digest(encode(sorted(names)))
  byte = sha256(("texsys/linked/32/" + seed).encode()).digest()[0]
  return seed, PHASES[int(byte >= 128) + int(byte >= 192)]


def assign(identities, forced):
  """Map each connected component to exactly one partition, independent of traversal order."""
  require(set(forced) <= identities.keys(), "Unknown development source")
  parent = {k: k for k in identities}

  def root(k):
    while k != parent[k]:
      parent[k] = parent[parent[k]]
      k = parent[k]
    return k

  anchors = {}
  for k, items in identities.items():
    for token in items:
      other = anchors.setdefault(token, k)
      a, b = root(k), root(other)
      if a != b:
        parent[max(a, b)] = min(a, b)
  groups = defaultdict(list)
  for k in identities:
    groups[root(k)].append(k)
  mapped = {}
  for names in groups.values():
    source, p = phase(names)
    known = not set(names).isdisjoint(forced)
    for k in names:
      mapped[k] = dict(component=source, prior_component=known, phase="dev" if known else p)
  return mapped


def shards(entries):
  """Keep each complete project together, including related nonprimary media."""
  for p in PHASES:
    for role in ("projects", "documents"):
      part = amount = size = groups = 0
      for key, row in sorted(entries.items()):
        if row["phase"] != p or row["kind"] != role or not row["files"]:
          continue
        items = len(row["files"])
        weight = sum(m["bytes"] for m in row["files"].values())
        require(items <= MAX_FILES and weight <= MAX_STREAM, "Unsupported single source")
        if groups and (amount + items > 1200 or size + weight > 256 * 1024**2 or groups >= 40):
          part += 1
          groups = amount = size = 0
        row["batch"] = f"{p}-{role}-{part:04d}"
        groups += 1
        amount += items
        size += weight
  return entries
