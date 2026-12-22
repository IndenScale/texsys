"""Locked electrical package target. Extraction is distinct from engineering approval."""

from texsys.evidence import write_json
from texsys.formal import _load_json
from texsys.packages import TexsysPackage
from texsys.project import inspect_project
from texsys.targets import Artifact, TargetDefinition, TargetResult

from .radial import project_radial


def build(context):
  source = context.root / inspect_project(context.root).source / "system.sdl.json"
  if not source.is_file() or source.resolve() != source:
    return TargetResult(
      "indeterminate", diagnostics=({"rule": context.target, "message": "Missing direct system.sdl.json"},)
    )
  try:
    result = project_radial(_load_json(source.read_text(encoding="utf-8")))
  except (KeyError, TypeError, ValueError) as e:
    return TargetResult("fail", diagnostics=({"rule": context.target, "message": str(e)},))
  output = context.build_path / (context.output or "radial.json")
  write_json(output, result)
  return TargetResult(
    "pass",
    artifacts=(Artifact(result["kind"], str(output)),),
    details={
      "assessment": result["assessment"],
      "unresolved_count": len(result["unresolved"]),
      "violation_count": len(result["violations"]),
    },
  )


class Electrical(TexsysPackage):
  name = "electrical"
  version = "0.1.0"

  def targets(self):
    return (TargetDefinition("electrical:radial-schedule", self.name, self.version, build, named_output=True),)


package = Electrical()
