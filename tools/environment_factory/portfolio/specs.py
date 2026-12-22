"""Fixed trusted drivers. Input material never supplies a program path, import name or dependency."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
ROOT = BASE.parents[1]
EQUIPMENT = ROOT / "refs/environment_factory/sizing.pdf"
ORIGIN = "https://www.vertiv.com/4a8abc/globalassets/products/thermal-management/high-density-solutions/liebert-xdu-coolant-distribution-units/vertiv-xdu-4501350-br-en-na-sl-70808-web.pdf"
CATALOG = "sha256:a161bf0c925ed97d18e6f23e0496e764fa476a2d4c8585edc901d28c2529295d"
# project with a committed uv.lock, trusted import directory, driver, interface
LANES = {
  "declaration": ("inbox", "inbox", "pipeline", "declaration"),
  "inventory": ("assemblies", "assemblies", "named", "inventory"),
  "notice": ("assemblies", "merit", "admit", "notice"),
  "jig": ("fixtures", "fixtures", "fixture_lab", "jig"),
  "inspection": ("flatstock", "flatstock", "stock", "batch"),
  "recording": ("time_series", "recordings", "bank", "raw"),
  "cycle": ("time_series", "travel", "rig", "raw"),
  "combined": ("time_series", "travel", "joint", "grouped"),
  "standby": ("time_series", "sections", "scoped", "grouped"),
}
