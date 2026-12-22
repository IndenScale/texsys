"""Independent composition gates for the two declaration families."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import augment as x  # noqa:E402

SHA = "sha256:" + "8" * 64
META = dict(group="reference", source=SHA, canonical="w")


def row(value=None, page=1):
  if not value:
    return dict(status="indeterminate", source=SHA, candidates=[])
  label = str(value) + "kW"
  pair = dict(text=label)
  anchor = dict(primary=pair, secondary=pair, optical=dict(text=label, match=True))
  fact = dict(
    printed_w=[[0, 1], [value * 1000, 1]],
    half_step_w=[[0, 1], [500, 1]],
    study_kw=value + 1,
    upper_w=[value * 1000 + 500, 1],
    scope="printed",
  )
  return dict(
    status="pass",
    source=SHA,
    candidates=[
      dict(
        kind="facility",
        page=page,
        positions=[anchor],
        status="pass",
        values=fact,
        reason=None,
        unread=[],
        originals=["a", "b"],
      )
    ],
  )


def test_new_and_repeated():
  items, claims, stats = x.join("w", META, row(), row(110))
  assert len(claims) == 1 and all(data.keys() == claims.keys() for data in items.values())
  assert not stats["lost"] and not stats["previous"]
  for p in (1, 4):
    items, claims, stats = x.join("w", META, row(110), row(110, p))
    assert not claims and not any(items.values()) and stats["retained"] == 1


def test_alias_and_disagreement():
  items, claims, stats = x.join("alias", META, row(), row(110))
  assert not any(items.values()) and not claims and stats["alias"]
  items, claims, stats = x.join("w", META, row(110), row(108))
  assert (
    not claims
    and not any(items.values())
    and len(stats["lost"]) == 1
    and stats["withheld"][0]["reason"] == "conflicting_duty"
  )
  items, claims, stats = x.join("w", META, row(110), row(108, 2))
  assert len(claims) == 1 and not stats["lost"] and stats["retained"] == 1


def test_missing_evidence_and_unsealed_phase():
  with pytest.raises(ValueError):
    x.join("w", META, row(), dict(row(100), source="other"))
  broken = row(101)
  broken["candidates"][0]["positions"][0]["optical"]["match"] = False
  with pytest.raises(ValueError):
    x.join("w", META, row(), broken)
  for args in [("dev", SHA), ("second", None), ("first", SHA)]:
    with pytest.raises(ValueError):
      x.parts(*args)
