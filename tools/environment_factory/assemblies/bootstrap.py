"""Resolve only the sealed laboratory sources. Input directories never enter the interpreter path."""

from __future__ import annotations
from pathlib import Path
import sys
import os

HOME = Path(__file__).resolve().parent
FACTORY = HOME.parent
ROOT = FACTORY.parents[1]
LAB = ROOT / "benchmarks/transfer"
os.environ.update(HARBOR_DISABLE_TELEMETRY="1", HARBOR_ALLOW_TELEMETRY="0", LITELLM_LOCAL_MODEL_COST_MAP="true")
sys.path[:0] = [str(HOME), str(FACTORY / "inbox"), str(FACTORY), str(LAB), str(ROOT / "src")]
