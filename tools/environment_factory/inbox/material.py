"""Bounded input inventory. The intake worker consumes bytes, not paths supplied by documents."""

from __future__ import annotations
from dataclasses import dataclass
import os
from pathlib import Path
import stat

from intake import digest, encode
from sensing import LIMITS

LOG_SUFFIX = ".observation"


@dataclass(frozen=True)
class File:
  path: Path
  relative: str
  size: int
  seal: str

  def read(self):
    raw = regular(self.path)
    if self.size != len(raw) or self.seal != digest(raw):
      raise ValueError("Source changed after discovery")
    return raw


@dataclass(frozen=True)
class Unit:
  source: File
  log: File | None

  @property
  def signature(self):
    return dict(primary=self.source.seal, observation=self.log.seal if self.log else None)

  @property
  def identity(self):
    return digest(encode(self.signature))

  @property
  def key(self):
    return "D" + self.identity[7:27].upper()


def regular(path: Path) -> bytes:
  before = path.lstat()
  if not stat.S_ISREG(before.st_mode):
    raise ValueError("Non-regular entry")
  if before.st_size > LIMITS["max_bytes"]:
    raise ValueError("File too large for the local import policy")
  with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
    live = os.fstat(stream.fileno())
    if not stat.S_ISREG(live.st_mode) or not os.path.samestat(live, before):
      raise ValueError("Unstable file identity")
    b = stream.read(LIMITS["max_bytes"] + 1)
    post = os.fstat(stream.fileno())
  if len(b) != before.st_size or live.st_mtime_ns != post.st_mtime_ns or live.st_size != post.st_size:
    raise ValueError("Unstable file size or time")
  return b


def discover(root: Path):
  """Every regular entry counts, including unknown formats and zero byte documents."""
  if root.is_symlink() or not (root.is_dir() or root.is_file()):
    raise ValueError("Expected a real input file or directory")
  base = root if root.is_dir() else root.parent
  queue = [root]
  companion = root.with_name(root.name + LOG_SUFFIX) if root.is_file() else None
  if companion and (companion.exists() or companion.is_symlink()):
    if not companion.is_file():
      raise ValueError("A companion observation must be a file")
    queue.append(companion)
  files = {}
  size = 0
  while queue:
    p = queue.pop()
    if p.is_symlink():
      raise ValueError("Do not traverse links in materials")
    if p.is_dir():
      queue.extend(sorted(p.iterdir()))
      if len(files) + len(queue) > LIMITS["max_files"] * 2:
        raise ValueError("Inventory bound")
      continue
    if len(files) >= LIMITS["max_files"]:
      raise ValueError("Inventory bound")
    name = p.relative_to(base).as_posix()
    if any(ord(x) < 32 for x in name):
      raise ValueError("Invalid source path")
    b = regular(p)
    size += len(b)
    if size > LIMITS["max_media_bytes"]:
      raise ValueError("Batch too large")
    files[name] = File(p, name, len(b), digest(b))
  if not files:
    raise ValueError("Empty material selection")
  secondary = {k for k in files if k.endswith(LOG_SUFFIX) and k[: -len(LOG_SUFFIX)] in files}
  if any(k[: -len(LOG_SUFFIX)] in secondary for k in secondary):
    raise ValueError("Observation of an observation is ambiguous")
  units = {}
  index = {}
  for name in sorted(files.keys() - secondary):
    primary = files[name]
    log = files.get(name + LOG_SUFFIX)
    unit = Unit(primary, log)
    existing = units.setdefault(unit.key, unit)
    if existing.signature != unit.signature:
      raise ValueError("Identity collision")
    index[name] = dict(
      subject=unit.key,
      bytes=primary.size,
      seal=primary.seal,
      auxiliary=log.relative if log else None,
      log_bytes=log.size if log else 0,
      log_seal=log.seal if log else None,
    )
  return dict(sorted(units.items())), dict(
    entries=index, documents=len(index), files=len(files), bytes=size, materials=len(units)
  )


def separate(root: Path, out: Path):
  src, dst = root.resolve(), out.resolve()
  if out.is_symlink() or src.is_relative_to(dst) or dst.is_relative_to(src):
    raise ValueError("Keep material, receipts, and export directories disjoint.")
