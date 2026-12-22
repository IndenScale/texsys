"""独立构造最小 VTU，错误应力、温度、连接和截断数据不得通过。"""

import struct

import pytest

from texsys.evidence import file_digest
from texsys.field_evidence import inspect_plane_vtu


def tiny(path, fault):
  payload = bytearray()
  tags = [
    '<VTKFile type="UnstructuredGrid" byte_order="LittleEndian"><UnstructuredGrid>',
    '<Piece NumberOfPoints="3" NumberOfCells="1">',
  ]

  def field(kind, name, data, components=1):
    code = {"Float64": "d", "Int32": "i", "UInt8": "B"}[kind]
    size = len(data) * struct.calcsize("<" + code)
    offset = len(payload) + (4 if fault == "offset" and name == "types" else 0)
    tags.append(
      f'<DataArray type="{kind}" Name="{name}" NumberOfComponents="{components}" format="appended" offset="{offset}"/>'
    )
    payload.extend(struct.pack(f"<I{len(data)}{code}", size, *data))

  tags.append("<Points>")
  field("Float64", "Points", [0, 0, 0, 1, 0, 0, 0, 0 if fault == "degenerate" else 1, 0], 3)
  tags.append("</Points><Cells>")
  field("Int32", "connectivity", [0, 1, 3 if fault == "index" else 2])
  field("Int32", "offsets", [3])
  field("UInt8", "types", [5])
  tags.append("</Cells><PointData>")
  field("Float64", "temp_c", [30.0, 31.0, float("nan") if fault == "nan" else 32.0])
  if fault != "absent":
    field("Float64", "von_mises_mpa", [0.0, 10.0, -0.01 if fault == "negative" else 3.0])
  tags.append('</PointData></Piece></UnstructuredGrid><AppendedData encoding="raw">_')
  raw = "".join(tags).encode() + payload + b"</AppendedData></VTKFile>"
  path.write_bytes(raw[:-32] if fault == "truncated" else raw)


def test_triangle_field_and_sample_range(tmp_path):
  path = tmp_path / "x.vtu"
  tiny(path, None)
  record = inspect_plane_vtu(path, magnitudes=("von_mises_mpa",), peak_c=32.1)
  assert record["sha256"] == file_digest(path)
  assert record["area_m2"] == 0.5 and record["temperature_peak_difference_k"] == pytest.approx(0.1)
  assert record["extrema"]["von_mises_mpa"] == {"min": 0.0, "max": 10.0}
  with pytest.raises(ValueError, match="temperature peak mismatch"):
    inspect_plane_vtu(path, magnitudes=("von_mises_mpa",), peak_c=32.25)


@pytest.mark.parametrize("bad", ["offset", "index", "degenerate", "nan", "absent", "negative", "truncated"])
def test_defective_field_is_rejected(tmp_path, bad):
  path = tmp_path / "x.vtu"
  tiny(path, bad)
  with pytest.raises(ValueError, match="invalid NGSolve field"):
    inspect_plane_vtu(path, magnitudes=("von_mises_mpa",), peak_c=32.0)
