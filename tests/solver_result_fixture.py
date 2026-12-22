"""Make explicitly synthetic, project-local solver records for protocol regressions only."""

from pathlib import Path
from tempfile import TemporaryDirectory

from texsys.derivation import external_solver_value_digest
from texsys.evidence import file_digest, write_json


def make_result_writer(request, project: Path):
  work = project / "build"
  work.mkdir(exist_ok=True)
  scratch = TemporaryDirectory(dir=work, prefix="test-solver-")
  request.addfinalizer(scratch.cleanup)

  def write(value, input_digest, *, field_path="pi_buses[HVDC-SRC].branch_resistance_ohm", unit="Ohm", residual=1e-9):
    dg = external_solver_value_digest(field_path, value, unit)
    path = Path(scratch.name) / (input_digest[7:] + dg[7:]) / "external/bus-impedance.json"
    base = {"input_digest": input_digest, "producer": "synthetic:protocol-test", "solver_version": "fixture-v1",
            "value": value, "converged": True, "residual": residual}
    write_json(path, {**base, "kind": "texsys.external-solver-result", "schema_version": 1,
                      "lock_digest": file_digest(project / "texsys.lock"), "project_digest": file_digest(project / "texsys.toml"),
                      "field_path": field_path, "unit": unit})
    rel = path.relative_to(project).as_posix()
    return {**base, "source_path": rel, "source": rel, "value_digest": dg, "source_digest": file_digest(path),
            "trust_level": "external-solver-attested"}

  return write
