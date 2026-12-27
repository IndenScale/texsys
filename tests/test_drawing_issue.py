"""Keep drawing references local when the same tags have differing meanings."""

from copy import deepcopy
from pathlib import Path
import sys

import pytest

from test_plant_drafting import build, copied, read, write

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools.drafting.issue import Volume, bind, differences, digest, load_volume, local  # noqa: E402


def trial():
  def book(name, src, dst, medium, family):
    node = dict(
      id="X", kind="pump", ports={"in": {"kind": "water", "direction": "in"}}, box=(37, 27, 43, 33), x=40, y=30
    )
    route = dict(src=src, dst=dst, id="chain", role="main", medium=medium, ports=["out", "in"], reverse=False)
    item = dict(op="text", text="X", points=[[40, 24]], h=3.1, length=9, align="middle")
    page = dict(id="S", nodes=[node], items=[item], profile="PFD", routes=[route], paper=[420, 297])
    return Volume(name, dict(family=family), dict(pages=[page]), b"", {})

  a = book("O", "X", "Y", "CHWR", "overview")
  b = book("P", "Y", "X", "CHWS", "process")
  c = deepcopy(b)
  c.key = "R"
  c.scene["pages"][0]["routes"][0].update(reverse=True, points=[[1, 2], [2, 3]])
  left = dict(sheet="O/S", focus="X", links=["X.out>Y.in/CHWR"], clip=[10, 12, 50, 50], absent=["Z"])
  right = dict(sheet="P/S", focus="X", links=["Y.out>X.in/CHWS"], clip=[10, 12, 50, 50])
  return {v.key: v for v in [a, b, c]}, [dict(title="Direction", left=left, right=right)]


def test_tag_matches_do_not_merge_physical_assets_or_confuse_signed_results():
  books, rows = trial()
  review, problems = differences(books, rows)
  assert [item["right"] for item in problems] == ["P", "R"]
  assert review[0]["conclusion"] == "indeterminate"
  obs = review[0]["right"]["observed"]
  assert not obs["P"]["Y.out>X.in/CHWS"]["reverse"]
  assert obs["R"]["Y.out>X.in/CHWS"]["reverse"]
  with pytest.raises(ValueError, match="undeclared reverse"):
    differences(books, [])


@pytest.mark.parametrize("field", ["ports", "medium", "direction", "node", "extra"])
def test_topology_must_match_in_a_family(field):
  books, rows = trial()
  page = books["R"].pages["S"]
  if field == "ports":
    page["routes"][0]["ports"][1] = "return"
  if field == "medium":
    page["routes"][0]["medium"] = "CHWR"
  if field == "direction":
    page["nodes"][0]["ports"]["in"]["direction"] = "out"
  if field == "node":
    page["nodes"][0]["kind"] = "water-load"
  if field == "extra":
    page["routes"].append(deepcopy(page["routes"][0]))
  with pytest.raises(ValueError, match="family port"):
    differences(books, rows)


@pytest.mark.parametrize(
  ("edit", "msg"),
  [
    (dict(links=["X.out>Y.in/CHWS"]), "missing or ambiguous"),
    (dict(absent=["Y"]), "recheck scope"),
    (dict(clip=[0, 0, 40, 50]), "clipped symbol"),
    (dict(clip=[0, 23, 86, 60]), "clipped label"),
    (dict(clip=[0, -1, 40, 50]), "outside paper"),
    (dict(clip=[90, 90, 100, 100]), "outside detail"),
    (dict(focus="Z"), "outside detail"),
    (dict(sheet="O/other"), "no sheet"),
    (dict(links=[]), "distinct evidence"),
  ],
)
def test_case_rejected_on_design_or_crop_changes(edit, msg):
  books, rows = trial()
  rows[0]["left"].update(edit)
  with pytest.raises(ValueError, match=msg):
    differences(books, rows)


def test_replay_needs_current_input_and_external_audit(tmp_path):
  project = copied(tmp_path)
  build(project)
  directory = project / "build/plant"
  spec = dict(folder="build/plant", revision="D01")
  (directory / "plant.pdf").write_bytes(b"unprinted")
  with pytest.raises(FileNotFoundError):
    load_volume(project, "A", spec)
  vol = load_volume(project, "A", spec, False)
  audit = dict(
    inputs=vol.record["assets"] | {"plant.pdf": vol.record["pdf"]},
    common={"tag": {"status": "unknown", "detail": "unknown"}},
    sheets=[dict(id=sid, status="pass", checks={"proof": {"status": "pass"}}) for sid in vol.pages],
    counts={"pass": len(vol.pages), "unknown": 1},
    status="unknown",
  )
  write(directory / "audit.json", audit)
  assert load_volume(project, "A", spec).record["pending"][0]["scope"] == "book"
  audit["common"]["tag"]["status"] = "fail"
  write(directory / "audit.json", audit)
  with pytest.raises(ValueError, match="audit rejected"):
    load_volume(project, "A", spec)
  (directory / "plant.pdf").write_bytes(b"changed")
  with pytest.raises(ValueError, match="audit inputs"):
    load_volume(project, "A", spec)
  path = directory / "system.sdl.json"
  model = read(path)
  model["components"]["Plant"]["connections"].pop()
  write(path, model)
  report = read(directory / "review.json")
  report["sha256"][path.name] = digest(path.read_bytes())
  write(directory / "review.json", report)
  with pytest.raises(ValueError, match="stale SDL"):
    load_volume(project, "A", spec)
  (directory / "plant.dxf").write_bytes(b"stale")
  with pytest.raises(ValueError, match="stale plant.dxf"):
    load_volume(project, "A", spec)
  with pytest.raises(ValueError, match="outside project"):
    local(project, "../build")


def test_bound_pdf_is_replayed_and_links_never_jump_volumes(tmp_path):
  pdf = pytest.importorskip("pymupdf")
  from tools.drafting.print_book import plot

  text = 'title="目录"\nsubtitle="试算"\nnote="独立工况"\nexternal_audit=false\n'
  for key in ("a", "b"):
    root = tmp_path / key
    project = copied(root)
    rec = project / "assets/book.json"
    recipe = read(rec)
    recipe["revision"] = key.upper()
    write(rec, recipe)
    build(project)
    directory = project / "build/plant"
    (directory / "plant.pdf").write_bytes(plot(read(directory / "drawing.json")))
    text += f'[volumes.{key}]\ntitle="泵组"\nsubtitle="试验"\nfolder="{directory.relative_to(tmp_path)}"\nfamily="pair"\nrevision="{key.upper()}"\n'
  path = tmp_path / "book.toml"
  path.write_text(text)
  counts = bind(path)
  assert counts["drawings"] == counts["unchanged_drawings"] == 8
  assert counts["pages"] == 9
  with pdf.open(path.with_suffix(".pdf")) as out:
    for j in range(1, 9):
      siblings = set(range(1, 5) if j <= 4 else range(5, 9))
      links = [r["page"] for r in out[j].get_links()]
      assert set(links) - siblings == {0, j + 4 if j <= 4 else j - 4}
  assert bind(path, True) == counts
  path.with_suffix(".pdf").write_bytes(b"altered")
  with pytest.raises(ValueError, match="stale issue"):
    bind(path, True)
  (directory / "plant.pdf").write_bytes(b"altered")
  with pytest.raises(ValueError, match="scene replay"):
    bind(path)
