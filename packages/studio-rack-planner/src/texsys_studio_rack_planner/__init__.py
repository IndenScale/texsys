"""Studio activity for a conceptual rack installation and port schedule."""

import json
from pathlib import Path

from texsys.studio import StudioPlugin

ASSETS = Path(__file__).parent / "assets"


class RackPlanner(StudioPlugin):
  manifest = json.loads((ASSETS / "manifest.json").read_text(encoding="utf-8"))
  frontend = ASSETS / "activity.tsx"

  def state(self, root, artifacts):
    return {}


plugin = RackPlanner()
