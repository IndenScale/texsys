"""File boundaries and leakage controls for public source intake."""

from io import BytesIO
from pathlib import Path
import sys
import tarfile
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import materials as m  # noqa:E402


def archive(home, items):
  src = home / "raw.tgz"
  with tarfile.open(src, "w:gz") as output:
    for name, data in items:
      entry = tarfile.TarInfo(name)
      if data is None:
        entry.type = tarfile.SYMTYPE
        entry.linkname = "../../outside"
        output.addfile(entry)
      else:
        entry.size = len(data)
        output.addfile(entry, BytesIO(data))
  return src


def test_opaque_paths(tmp_path):
  src = archive(
    tmp_path,
    [
      ("top/板/round.KICAD_PCB", b"123"),
      ("top/LICENSE.txt", b"work"),
      ("top/config.keymap", b"input"),
      ("top/link.step", None),
      ("top/../../file.stp", b"x"),
      ("/a/p.png", b"bad"),
      ("top/..\\outside.pdf", b"bad"),
      ("top/n.csv", b""),
      ("top/README.md", b"notes"),
      ("top/.github/build.yml", b"no"),
      ("top/package.json", b"bad"),
    ],
  )
  record = m.inspect(src)
  root = tmp_path / "out"
  assert record == m.examine(src, "projects", root)
  assert record["skipped"] == dict(non_regular=1, unsafe_path=3, outside=3, zero_length=1)
  assert record["licenses"][0]["sha"] == m.digest(b"work")
  assert set(record["files"]) == {"D/f00000.kicad_pcb", "f00001.keymap"}
  assert (root / "D/f00000.kicad_pcb").read_bytes() == b"123"
  assert not (tmp_path / "outside.pdf").exists()
  with pytest.raises(FileExistsError):
    m.inspect(src, root)


@pytest.mark.parametrize(
  "items,reason",
  [
    ([("a/foo.svg", b"a"), ("a/foo.svg", b"b")], "ambiguous_member"),
    ([("a/foo.svg", b"a"), ("b/bar.svg", b"b")], "multiple_roots"),
  ],
)
def test_reject_incomplete_portfolios(tmp_path, items, reason):
  data = m.examine(archive(tmp_path, items), "projects")
  assert data["files"] == {} and data["reason"] == reason
  assert data["status"] == "indeterminate"


def test_truncated_and_excessive(tmp_path):
  src = archive(tmp_path, [("a/foo.json", b"yes")])
  with pytest.raises(m.Bound, match="member_limit"):
    m.inspect(src, members=0)
  with pytest.raises(m.Bound, match="stream_limit"):
    m.inspect(src, limit=1000)
  src.write_bytes(src.read_bytes()[:-7])
  assert m.examine(src, "projects")["reason"] == "archive_error"


def test_absent_media_and_pdf_change(tmp_path):
  src = archive(tmp_path, [("a/README", b"doc")])
  assert m.examine(src, "projects")["status"] == "no_media"

  def read(data):
    fp = tmp_path / "item.pdf"
    fp.write_bytes(data)
    return m.examine(fp, "documents")["files"]["f00000.pdf"]["sha"]

  assert read(b"%PDF-1") != read(b"%PDF-2") == m.digest(b"%PDF-2")


def test_linkage_transitive_and_order_independent():
  rows = {"a": ["own:X"], "b": ["own:X", "doc:Y"], "c": ["doc:Y", "other"], "d": ["vendor:z", "other"], "e": []}
  result = m.assign(rows, {"d"})
  assert result == m.assign(dict(reversed(rows.items())), {"d"})
  assert {v["phase"] for k, v in result.items() if k != "e"} == {"dev"}
  assert len({v["component"] for v in result.values()}) == 2
  assert not result["e"]["prior_component"]
  assert len({m.phase([str(j)])[1] for j in range(1000)}) == 3
  with pytest.raises(ValueError):
    m.assign(rows, {"f"})


def test_whole_shards():
  rows = {
    k: dict(phase="first", kind="projects", files={"a": dict(bytes=n * 1024**2)})
    for k, n in zip("abcde", (128, 128, 129, 384, 64), strict=True)
  }
  assert [v["batch"] for v in m.shards(rows).values()] == ["first-projects-%04d" % n for n in [0, 0, 1, 2, 3]]
  rows["a"]["files"]["a"]["bytes"] = m.MAX_STREAM + 1
  with pytest.raises(ValueError):
    m.shards(rows)
