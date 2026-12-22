"""Recover the verified projection table from an offline HTML export. No page scripts are executed."""

from argparse import ArgumentParser
import base64
import gzip
from io import BytesIO
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import export_index as index  # noqa:E402
from review_export import x, check, pins  # noqa:E402


def unpack(path):
  marker = b'<script type="application/octet-stream" id="catalogue">'
  check(path.is_file() and not path.is_symlink() and path.stat().st_size <= 128 * 1024**2, "Unrecognized file")
  data = path.read_bytes()
  check(data.count(marker) == 1, "Missing or multiple projection tables")
  raw = data.partition(marker)[2].partition(b"</script>")[0]
  blob = base64.b64decode(raw, validate=True)
  with gzip.GzipFile(fileobj=BytesIO(blob), mode="rb") as f:
    body = f.read(64 * 1024**2 + 1)
  check(len(body) <= 64 * 1024**2 and x.study.lib.digest(body) == index.DATA, "Wrong projection bytes")
  return body


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("html", type=Path)
  p.add_argument("dest", type=Path)
  args = p.parse_args()
  data = unpack(args.html)
  pins()
  if not args.dest.exists():
    with args.dest.open("xb") as f:
      f.write(data)
  result = index.catalogue(args.dest)
  print(index.DATA, result["counts"])


if __name__ == "__main__":
  main()
