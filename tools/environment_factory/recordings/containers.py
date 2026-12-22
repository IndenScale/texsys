"""Bounded raw records. No member path supplied by a publisher is ever opened on the host."""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile, BadZipFile
import tarfile
import gzip
import lzma
import stat
import unicodedata

from record_paths import require, Outside, local

COUNT = 12_000
TOTAL = 4 * 1024**3
LIMIT = 2 * 1024**3
SHEET = 64 * 1024**2
MAGIC_XZ = b"\xfd7zXZ\x00"
MAGIC_GZ = b"\x1f\x8b"


@dataclass(frozen=True)
class Member:
  key: str
  file: Path | None
  size: int
  kind: str
  seal: str | None


def probe(path, limit=8192):
  with path.open("rb") as f:
    return f.read(limit)


def admissible(key, seen):
  name = unicodedata.normalize("NFC", key).casefold().rstrip("/")
  parts = PurePosixPath(name).parts
  require(
    name
    and len(name) <= 1024
    and "\\" not in name
    and ":" not in name
    and all(ord(c) >= 32 for c in name)
    and not name.startswith("/")
    and all(s not in ("..", ".") for s in name.split("/")),
    "ambiguous_container_path",
  )
  require(name not in seen, "archive_name_collision")
  seen.add(name)
  require(len(seen) <= COUNT and len(parts) <= 40, "archive_item_limit")


def copy(stream, dest, maxbytes, expected=None):
  size = 0
  with dest.open("xb") as f:
    while block := stream.read(1024**2):
      size += len(block)
      require(size <= maxbytes, "expanded_byte_limit")
      f.write(block)
  require(expected is None or size == expected, "incomplete_member")
  return size


def medium(sample):
  if sample.startswith(b"PAR1"):
    return "parquet"
  if sample.startswith(b"PK\x03\x04"):
    return "package"
  if sample.startswith((MAGIC_XZ, MAGIC_GZ)) or sample[257:262] == b"ustar":
    return "archive"
  if not sample or b"\0" in sample:
    return "binary"
  if any(b in sample.split(b"\n", 1)[0] for b in (b",", b"\t", b";")):
    return "text"
  return "untyped"


def member(key, path):
  kind = medium(probe(path))
  if kind == "package":
    with ZipFile(path) as z:
      kind = "workbook" if "xl/workbook.xml" in z.namelist() else "nested_archive"
  return Member(key, path, path.stat().st_size, kind, local.file_sha(path))


def unpack_zip(path, directory):
  seen = set()
  total = 0
  members = []
  with ZipFile(path) as z:
    if "xl/workbook.xml" in z.namelist():
      require(path.stat().st_size <= SHEET, "workbook_size_limit")
      return [member("raw", path)]
    require(len(z.infolist()) <= COUNT, "archive_item_limit")
    for i, entry in enumerate(z.infolist()):
      admissible(entry.filename, seen)
      mode = stat.S_IFMT(entry.external_attr >> 16)
      require(
        mode in (0, stat.S_IFREG, stat.S_IFDIR) and not entry.flag_bits & 1 and entry.compress_type in (0, 8),
        "special_or_encrypted_entry",
      )
      total += entry.file_size
      require(total <= TOTAL and entry.file_size <= LIMIT, "archive_size_limit")
      if entry.is_dir():
        continue
      dest = directory / str(i)
      with z.open(entry) as f:
        copy(f, dest, LIMIT, entry.file_size)
      members.append(member(entry.filename, dest))
  return members


def unpack_tar(path, directory):
  seen = set()
  members = []
  total = 0
  with tarfile.open(path, "r:") as archive:
    for i, entry in enumerate(archive):
      admissible(entry.name, seen)
      require(entry.isdir() or (entry.isfile() and not entry.issparse()), "special_archive_member")
      if entry.isdir():
        continue
      total += entry.size
      require(0 <= entry.size <= LIMIT and total <= TOTAL, "archive_size_limit")
      dest = directory / str(i)
      with archive.extractfile(entry) as stream:
        copy(stream, dest, LIMIT, entry.size)
      members.append(member(entry.name, dest))
  return members


def decode_xz(path, dest):
  decoder = lzma.LZMADecompressor(memlimit=256 * 1024**2)
  count = 0
  with path.open("rb") as f, dest.open("xb") as out:
    while not decoder.eof:
      chunk = f.read(65536) if decoder.needs_input else b""
      require(chunk or not decoder.needs_input, "incomplete_compression")
      block = decoder.decompress(chunk, max_length=1024**2)
      count += len(block)
      require(count <= TOTAL, "expansion_budget")
      out.write(block)
    require(not decoder.unused_data and not f.read(1), "trailing_compression")


def scan(path, directory):
  require(path.stat().st_size <= LIMIT, "original_size_limit")
  header = probe(path)
  source = path
  if header.startswith(MAGIC_GZ):
    source = directory / "payload"
    with gzip.open(path, "rb") as stream:
      copy(stream, source, TOTAL)
  elif header.startswith(MAGIC_XZ):
    source = directory / "payload"
    decode_xz(path, source)
  raw = probe(source)
  if raw[257:262] == b"ustar":
    return unpack_tar(source, directory)
  if raw.startswith(b"PK\x03\x04"):
    return unpack_zip(source, directory)
  require(source.stat().st_size <= LIMIT, "expanded_member_size")
  return [member("raw", source)]


def visit(path, callback):
  with TemporaryDirectory() as folder:
    try:
      parts = scan(path, Path(folder))
      require(parts, "empty_container")
    except (BadZipFile, gzip.BadGzipFile, lzma.LZMAError, tarfile.TarError, EOFError) as e:
      raise Outside("damaged_or_unreadable_archive") from e
    return callback(parts)
