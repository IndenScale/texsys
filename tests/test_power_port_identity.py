"""A circuit terminal must identify the same physical interface in all three representations."""

import json
from pathlib import Path
import tomllib
import xml.etree.ElementTree as ET

import pytest
from pxr import Usd, UsdGeom

LIB = Path(__file__).resolve().parents[1] / "packages"


@pytest.mark.parametrize("package,prefix,count", [("electrical", "elec-", 14), ("hvac-equipment", "therm-", 12)])
def test_generated_port_identity(package, prefix, count):
  entries = list((LIB / package / "src/library/modules").glob(f"{prefix}*/module.toml"))
  assert len(entries) >= count
  for entry in entries:
    manifest = tomllib.loads(entry.read_text())
    assets = {name: entry.parent / a["path"] for name, a in manifest["assets"].items()}
    doc = json.loads(next(entry.parent.glob("*.sdl.json")).read_text())
    ports = doc["components"][doc["root"]]["ports"]
    symbol = ET.parse(assets["symbol"])
    geometry = Usd.Stage.Open(str(assets["geometry"]))
    spec = json.loads(assets["specification"].read_text())
    assert ports.keys() == manifest["port_bindings"].keys() == spec["interfaces"].keys()
    for port, refs in manifest["port_bindings"].items():
      (circle,) = symbol.findall(f".//*[@id='{refs['symbol']}']")
      assert circle.get("data-port") == port, (entry, port)
      frame = UsdGeom.Xform(geometry.GetPrimAtPath(refs["geometry"]))
      pos = frame.ComputeLocalToWorldTransform(Usd.TimeCode.Default()).ExtractTranslation()
      normal = frame.GetPrim().GetAttribute("texsys:normal").Get()
      assert list(pos) == pytest.approx(spec["interfaces"][port]["position_m"])
      assert list(normal) == pytest.approx(spec["interfaces"][port]["normal"])
