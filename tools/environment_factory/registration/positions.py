"""Offline KiCad bridge for declarations of key locations. The project is read as data only."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path[:0] = ["/bridge", "/addons"]
import observe  # noqa:E402

BASE = Path("/work")


def inspect(temp):
  board = observe.pcbnew.LoadBoard(str(observe.BOARD))
  if not board:
    return dict(status="indeterminate", reason="unsupported_board")
  if len(board.GetFootprints()) > 5000:
    return dict(status="indeterminate", reason="footprint_limit")
  row = dict(placement=observe.placement(board))
  # Preserve physical evidence even on unrecognised or ambiguous electrical networks.
  try:
    row["matrix"] = observe.matrix(board)
  except (KeyError, IndexError, ValueError, RuntimeError, AssertionError, TypeError) as exc:
    row["matrix_error"] = type(exc).__name__
  del board
  out = BASE / "positions.csv"
  result = observe.command(
    ["export", "pos", "--units", "mm", "--format", "csv", "--side", "both"], out, temp / "pos.log"
  )
  if result["code"] != 0 or not out.is_file() or not 0 < out.stat().st_size < 16 * 1024**2:
    return dict(status="indeterminate", reason="positions_unavailable", position=result)
  row["coordinates"] = observe.digest(out.read_bytes())
  xml = temp / "features.xml"
  row["export"] = observe.command(["export", "ipc2581", "--units", "mm", "--version", "C"], xml, temp / "ipc.log")
  if row["export"]["code"] == 0 and xml.is_file() and 0 < xml.stat().st_size < 360 * 1024**2:
    try:
      with xml.open("rb") as stream:
        row["ipc"] = observe.exchange(stream)
      row["export_commitment"] = observe.digest(xml.read_bytes())
    except (KeyError, ValueError, observe.ET.ParseError) as exc:
      row["ipc_error"] = type(exc).__name__
  return dict(status="pass", **row)


def main():
  row = dict(source=observe.digest(observe.BOARD.read_bytes()), system=observe.pcbnew.GetBuildVersion())
  try:
    with TemporaryDirectory() as tmp:
      row.update(inspect(Path(tmp)))
  except (OSError, RuntimeError) as exc:
    row.update(status="indeterminate", reason="unreadable_native", detail=type(exc).__name__)
  data = observe.datum(row)
  if len(data) > 32 * 1024**2:
    data = observe.datum(dict(source=row["source"], system=row["system"], status="indeterminate", reason="record_size"))
  with (BASE / "layout.json").open("xb") as f:
    f.write(data + b"\n")


if __name__ == "__main__":
  main()
