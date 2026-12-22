"""Install one immutable reference curve in the local research tool cache."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from specs import BASE, EQUIPMENT, CATALOG, ORIGIN  # noqa:E402

sys.path.insert(0, str(BASE))
from intake import acquire  # noqa:E402


if __name__ == "__main__":
  EQUIPMENT.parent.mkdir(exist_ok=True, parents=True)
  p = acquire(EQUIPMENT.parent, EQUIPMENT.name, ORIGIN, CATALOG, True)
  print(CATALOG, p)
