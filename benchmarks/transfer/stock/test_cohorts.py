from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import citations  # noqa:E402
from cohorts import identities, reader  # noqa:E402


def test_byte_spans_and_exclusions():
  data = (
    "支持 https://github.com/no/example\nHardware Supported: [board](https://github.com/U-A/A.git)\r\n"
    "Hardware Availability https://github.com/u-a/b/tree/main and https://github.com/topics/boards\n"
    "Hardware Supported https://example.org/u/a\n"
  ).encode()
  (a, (m, n, ta)), (b, (s, e, tb)) = list(citations(data))
  assert (a, b) == ("u-a/a", "u-a/b")
  assert data[m:n].endswith(b"/U-A/A.git") and data[s:e] == b"https://github.com/u-a/b"
  assert (ta, tb) == (["hardware supported"], ["hardware availability"])


def test_joint_components_and_change():
  index = dict(
    projects={
      k: [[n + "/readme.md"]]
      for k, n in zip(
        ("a/b", "a/c", "d/r", "f/t", "z/r", "m/l", "v/v"), ("1", "2", "2/other", "3", "4", "5", "6"), strict=True
      )
    },
    excluded={"prior/k": [["4/other/readme.md"]]},
  )
  entries = {
    k: dict(key=k, files={"f": dict(sha=a)}, source=None)
    for k, a in zip(index["projects"], ("a", "b", "c", "c", "d", "e", "f"), strict=True)
  }
  old = {"known": dict(source="g", files={"p": dict(sha="c")})}
  a = identities(index, entries, {"m/o"}, old)
  assert len({a[k]["component"] for k in ("a/b", "a/c", "d/r", "f/t")}) == 1
  assert {k for k, v in a.items() if v["prior_component"] and v["phase"] == "dev"} == set(entries) - {"v/v"}
  assert a == identities(index, dict(reversed(list(entries.items()))), {"m/o"}, old)
  old["known"]["files"]["p"]["sha"] = "changed"
  b = identities(index, entries, {"m/o"}, old)
  assert not b["f/t"]["prior_component"] and b["v/v"] == a["v/v"]
  with pytest.raises(KeyError):
    identities(dict(index, projects={}), entries, {}, old)
  with pytest.raises(ValueError):
    reader.assign({}, {"absent"})
