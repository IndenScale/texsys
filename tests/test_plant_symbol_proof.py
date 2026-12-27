"""The drawing atlas must distinguish a visual precedent from a functional analogy."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import pytest
from texsys_plant_drafting.catalog import CATALOG

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))


def test_catalogue_does_not_claim_sources_for_local_abstractions():
  assert {k for k, v in CATALOG.items() if v["reference"] == "project"} == {
    k for k, v in CATALOG.items() if v["reference_scope"] == "project"
  }
  assert all(v["reference_note"] for v in CATALOG.values())
  assert CATALOG["PDT"]["reference_scope"] == CATALOG["cdu"]["reference_scope"] == "function"
  assert CATALOG["bypass"]["reference"] == "project"
  assert CATALOG["breaker"]["reference"] == "gx/80"
  assert CATALOG["earth"]["reference"] == "hn/48"


@pytest.mark.parametrize(
  "fault", ["none", "source", "renumber", "crop", "missing", "unknown", "duplicate", "drift", "view", "mask"]
)
def test_window_provenance(fault):
  pytest.importorskip("pymupdf")
  from tools.drafting.symbol_proof import WINDOWS, INDEX, check_index

  w = json.loads(WINDOWS.read_text())
  idx = json.loads(INDEX.read_text())
  cat = deepcopy(CATALOG)
  row = w["sheets"][0][1]
  key, ref, box, _ = row
  original = next(x for x in idx if x["id"] == ref.split("/")[0])
  if fault == "none":
    assert sum(check_index(w, cat, idx).values()) == len(cat)
    return
  if fault == "source":
    row[1] = "utx/76"
  if fault == "renumber":
    cat[key]["reference"] = "utx/75"
  if fault == "crop":
    box[0] = box[2] + 1
  if fault == "missing":
    w["sheets"].pop(0)
  if fault == "unknown":
    row[0] = "bypass"
  if fault == "duplicate":
    w["sheets"][0][2] = row
  if fault == "drift":
    original["sha256"] = "f" * 64
  if fault == "view":
    next(p for p in original["sheets"] if str(p["page"]) == ref.split("/")[1])["view_cw"] = 90
  if fault == "mask":
    cat["PDT"]["reference_scope"] = "project"
  with pytest.raises(ValueError):
    check_index(w, cat, idx)
