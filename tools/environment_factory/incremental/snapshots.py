"""Immutable, content-deduplicated transport. Only trusted byte inventories can be reused or materialized."""

from __future__ import annotations
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo
import json
import os
import re
import stat
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from domains import check, fingerprint, file_sha  # noqa:E402
from texsys.strict_json import loads  # noqa:E402
from harbor_pack import inventory  # noqa:E402

FORMAT = "texsys.delivery.snapshot/1"
LIMIT = 512 << 20
MAX_FILES = 200000
SEAL = re.compile("sha256:[0-9a-f]{64}")
BATCH = "batch/release"
HARBOR = BATCH + "/harbor/primary"


def digest(data):
  return "sha256:" + sha256(data).hexdigest()


def path_ok(name):
  return (
    isinstance(name, str)
    and 0 < len(name) <= 1024
    and not re.search(r"[\x00-\x1f\x7f\\:]", name)
    and all(s and s not in (".", "..") for s in name.split("/"))
  )


def checked_bytes(path, pin):
  check(type(pin) is str and SEAL.fullmatch(pin), "An external archive digest is required")
  attrs = path.lstat()
  check(
    stat.S_ISREG(attrs.st_mode) and attrs.st_nlink == 1 and 0 < attrs.st_size <= LIMIT,
    "Expected a single bounded regular archive",
  )
  with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
    check(os.path.samestat(attrs, os.fstat(f.fileno())), "Replaced archive")
    b = f.read(attrs.st_size + 1)
  check(len(b) == attrs.st_size and digest(b) == pin, "Snapshot bytes changed")
  return b


class Tree:
  def __init__(self):
    self.paths = {}
    self.blobs = {}
    self.used = 0

  def enter(self, path, data=None, bits=0):
    check(path_ok(path), "Invalid artifact key")
    if data is None:
      check(self.paths.get(path) is None, "File shadows directory")
      self.paths[path] = None
      return
    check(
      type(data) is bytes and type(bits) is int and not bits & ~0o111 and path not in self.paths,
      "Duplicate file or invalid mode",
    )
    seal = digest(data)
    self.paths[path] = [seal, bits]
    if seal not in self.blobs:
      self.used += len(data)
      check(self.used <= LIMIT, "Snapshot volume exceeded")
      self.blobs[seal] = data
    else:
      check(self.blobs[seal] == data, "Digest collision")

  def mkdir(self, path):
    sofar = []
    for s in path.split("/"):
      sofar.append(s)
      self.enter("/".join(sofar))

  def file(self, path, data, mode=0):
    parent = path.rpartition("/")[0]
    if parent:
      self.mkdir(parent)
    self.enter(path, data, mode)

  def get(self, path):
    return self.blobs[self.paths[path][0]]

  def read(self, path):
    return loads(self.get(path).decode())

  def capture(self, base, path):
    self.mkdir(base)
    present = inventory(path)
    for sub, row in present.items():
      key = base + "/" + sub
      if row is None:
        self.enter(key)
      else:
        self.enter(key, (path / sub).read_bytes(), row[1])
        check(self.paths[key] == row, "Artifact changed during binding")

  def under(self, base):
    check(base in self.paths and self.paths[base] is None, "Missing root")
    prefix = base + "/"
    return {p[len(prefix) :]: v for p, v in self.paths.items() if p.startswith(prefix)}

  def graft(self, source, base):
    self.mkdir(base)
    for sub, row in source.under(base).items():
      path = base + "/" + sub
      if row is None:
        self.enter(path)
      else:
        self.enter(path, source.blobs[row[0]], row[1])

  def validate(self):
    check(0 < len(self.paths) <= MAX_FILES and self.used <= LIMIT, "Unexpected archive volume")
    referenced = set()
    total = 0
    for name, details in self.paths.items():
      check(path_ok(name) and (name.split("/", 1)[0] in {"projection", "batch"}), "Nonportable output path")
      parent = name.rpartition("/")[0]
      check(not parent or self.paths.get(parent, False) is None, "Missing directory or shadowed entry")
      if details is None:
        continue
      check(
        type(details) is list
        and len(details) == 2
        and type(details[0]) is str
        and details[0] in self.blobs
        and type(details[1]) is int
        and not details[1] & ~0o111,
        "Invalid output entry",
      )
      referenced.add(details[0])
      total += len(self.blobs[details[0]])
    check(total <= 8 * LIMIT and referenced == self.blobs.keys(), "Unexpected artifact expansion or unbound data")
    return total

  def publish(self, base, out):
    check(not out.exists() and not out.is_symlink(), "Use a fresh output")
    entries = self.under(base)
    out.mkdir(parents=True)
    for key in sorted(entries):
      location = out / key
      value = entries[key]
      if value is None:
        location.mkdir()
      else:
        with location.open("xb") as stream:
          stream.write(self.blobs[value[0]])
        location.chmod(0o644 | value[1])
    check(inventory(out) == entries, "Round trip changed the files")

  def receipt(self, engine):
    return dict(
      engine=engine,
      projection=fingerprint(self.under("projection")),
      batch=fingerprint(self.under(BATCH)) if BATCH in self.paths else None,
    )

  def pack(self, temp, producer, engine, metrics):
    expanded = self.validate()
    body = self.receipt(engine)
    header = dict(
      version=FORMAT, compiler=producer, body=body, content=fingerprint(body), paths=self.paths, timing=metrics
    )
    meta = json.dumps(header, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()

    def add(archive, name, content):
      entry = ZipInfo(name)
      entry.create_system = 3
      entry.external_attr = 0o100644 << 16
      archive.writestr(entry, content, compress_type=ZIP_STORED)

    with ZipFile(temp, "x") as archive:
      add(archive, "index.json", meta)
      for h in sorted(self.blobs):
        add(archive, h[7:], self.blobs[h])
    check(temp.stat().st_size <= LIMIT, "Snapshot transport limit")
    return dict(
      archive=file_sha(temp),
      content=header["content"],
      files=sum(v is not None for v in self.paths.values()),
      objects=len(self.blobs),
      expanded=expanded,
      bytes=temp.stat().st_size,
    )


def read_snapshot(path, pin, producer, engine):
  tree = Tree()
  with ZipFile(BytesIO(checked_bytes(path, pin))) as archive:
    names = archive.namelist()
    check(
      names
      and names[0] == "index.json"
      and names == ["index.json", *sorted(set(names[1:]))]
      and len(names) <= MAX_FILES + 1,
      "Duplicate or unordered archive entries",
    )
    check(
      sum(i.file_size for i in archive.infolist()) <= LIMIT
      and all(
        i.compress_type == ZIP_STORED and i.file_size == i.compress_size and not i.is_dir() for i in archive.infolist()
      ),
      "Unrecognized archive encoding",
    )
    obj = loads(archive.read(names[0]).decode())
    check(
      obj["version"] == FORMAT and obj["compiler"] == producer and obj["body"]["engine"] == engine,
      "Incompatible version",
    )
    for key in names[1:]:
      seal = "sha256:" + key
      check(SEAL.fullmatch(seal), "Unknown archive entry")
      b = archive.read(key)
      check(digest(b) == seal, "Invalid object binding")
      tree.blobs[seal] = b
      tree.used += len(b)
  tree.paths = obj["paths"]
  tree.validate()
  body = tree.receipt(engine)
  check(obj["body"] == body and obj["content"] == fingerprint(body), "Incorrect release binding")
  return tree, obj
