"""Exercise the same datacenter:service-study contract used by locked project builds."""

from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as xml

import pytest

from texsys_datacenter.service_study import evaluate_services
from texsys_datacenter.service_routes import Box, Link, Port


def case():
  units = [Box("s", (-1, -2, 0), (1, 2, 1)), Box("p", (7, -2, 0), (9, 2, 1)), Box("r", (15, -2, 0), (17, 2, 1))]
  links = [
    Link("a", Port("s", "s", (0, 1, 1)), Port("p", "i", (7.5, 1, 1)), (2,), 0.14, 0.5, 0.25),
    Link("b", Port("p", "o", (8.5, 1, 1)), Port("r", "r", (16, 1, 1)), (2,), 0.14, 0.5, 0.25),
    Link("c", Port("s", "e", (0, -1, 1)), Port("p", "e", (8, -1, 1)), (2.6,), 0.06, 0.5, 0.2),
  ]
  return json.loads(
    json.dumps(
      {
        "schema_version": 1,
        "geometry": {
          "world": asdict(Box("room", (-2, -4, 0), (18, 4, 4))),
          "units": [asdict(u) for u in units],
          "obstacles": [],
          "x": [],
          "y": [-3, 0, 3],
          "clearance_m": 0.1,
          "links": [asdict(link) for link in links],
        },
        "branches": [
          {
            "id": "W",
            "kind": "water",
            "legs": ["a", "b"],
            "parameters": {"inside_m": 0.18, "k_equipment": 4, "k_elbow": 0.5},
            "operating": {
              "tube": {
                "tube": {"outer_m": 0.196, "length_m": 0.065, "young_pa": 2e11, "poisson": 0.3},
                "pressure_pa": 200000,
                "mesh_m": 0.01,
              },
              "pulse": dict(
                net="a",
                flow_m3_s=0.04,
                density_kg_m3=998,
                cp_j_kgk=4180,
                initial_c=20,
                pulse_kw=30,
                duration_s=15,
                cells=48,
              ),
            },
          },
          {
            "id": "E",
            "kind": "phase",
            "legs": ["c"],
            "parameters": dict(
              area_mm2=16, metal_c=45, rho20_ohm_m=1.7e-8, alpha_per_k=0.004, ac_multiplier=1, x_ohm_m=0.00008
            ),
            "operating": {
              "terminal": {
                "terminal": dict(
                  dimensions_m=[0.048, 0.012, 0.003],
                  hole_m=None,
                  contact_ohm=0.0003,
                  rho20_ohm_m=1.7e-8,
                  alpha_per_k=0.004,
                  conductivity_w_mk=390,
                  ambient_c=30,
                  convection_w_m2k=9,
                  foot_w_m2k=35,
                ),
                "current_a": 12,
                "mesh_m": 0.003,
              }
            },
          },
        ],
      }
    )
  )


@pytest.mark.parametrize(
  "bad",
  [
    "orphan",
    "duplicate",
    "order",
    "field",
    "terminal",
    "envelope",
    "port",
    "unused",
    "version",
    "branch",
    "traversal",
    "pulse",
    "outside",
    "clash",
  ],
)
def test_bad_linkage_and_inputs_rejected(bad):
  data = case()
  geometry = data["geometry"]
  water, wire = data["branches"]
  if bad == "orphan":
    water["legs"] = ["not_a_net"]
  if bad == "duplicate":
    data["branches"].append(wire | {"id": "E2"})
  if bad == "order":
    water["legs"].reverse()
  if bad == "field":
    wire["parameters"]["terminal_r_ohm"] = 0.001
  if bad == "terminal":
    del wire["operating"]["terminal"]["current_a"]
  if bad == "envelope":
    geometry["links"][0]["radius"] = 0.095
  if bad == "port":
    geometry["links"][0]["end"]["unit"] = "x"
  if bad == "unused":
    data["branches"].pop()
  if bad == "version":
    data["schema_version"] = True
  if bad == "branch":
    wire["kind"] = "mixed"
  if bad == "traversal":
    wire["id"] = "../E"
  if bad == "pulse":
    water["operating"]["pulse"]["net"] = "c"
  if bad == "outside":
    geometry["world"]["hi"][2] = 2.5
  if bad == "clash":
    geometry["obstacles"] = [asdict(Box("denied", (0, 0, 0), (1, 1, 0.5)))]
  with pytest.raises((ValueError, KeyError)):
    evaluate_services(data)


def test_build_reloads_changed_geometry_and_has_readable_field_artifacts(tmp_path):
  root = Path(__file__).resolve().parents[1]
  project = tmp_path / "unit"
  (project / "src").mkdir(parents=True)
  (project / "assets").mkdir()
  source = project / "assets/input.json"
  data = case()
  source.write_text(json.dumps(data))
  (project / "texsys.toml").write_text(f"""schema_version = 1
[project]
name = "service-test"
[layout]
source = "src"
assets = "assets"
build = "build"
[build]
default_targets = ["study"]
[build.targets.study]
using = "datacenter:service-study"
scope = {{source="assets/input.json"}}
output = "build/network/services.json"
[dependencies]
datacenter = {{path="{root}/packages/datacenter",version="0.1.0"}}
""")

  def cli(cmd):
    return subprocess.run([sys.executable, "-m", "texsys", cmd, "-p", str(project)], text=True, capture_output=True)

  for command in ("lock", "build"):
    proc = cli(command)
    assert proc.returncode == 0, proc.stdout + proc.stderr
  folder = project / "build/network"
  report = json.loads((folder / "services.json").read_text())
  assert report["engineering_acceptance"] == "indeterminate"
  a, b = (report["branches"][tag] for tag in ("W", "E"))
  assert a["network"]["k_minor"] == 6
  assert b["network"]["r_ohm"] == pytest.approx(b["terminal"]["terminal_ohm"] + b["extracted"]["wire_r_ohm"])
  for name, fields in [("W", a["tube"]), ("E", b["terminal"])]:
    piece = xml.parse(folder / (name + ".vtu")).find("./UnstructuredGrid/Piece")
    assert int(piece.get("NumberOfPoints")) == fields["vertices"]
    assert int(piece.get("NumberOfCells")) == fields["tetrahedra"]
    for block in ("PointData", "CellData"):
      size = fields["vertices" if block == "PointData" else "tetrahedra"]
      assert all(len(f.text.split()) == size * int(f.get("NumberOfComponents", "1")) for f in piece.find(block))
  data["geometry"]["links"][0]["bend_radius_m"] = 0.35
  source.write_text(json.dumps(data))
  proc = cli("build")
  assert proc.returncode == 0, proc.stdout + proc.stderr
  updated = json.loads((folder / "services.json").read_text())
  assert updated["input_digest"] != report["input_digest"]
  assert updated["branches"]["W"]["pulse"]["residence_s"] < a["pulse"]["residence_s"]
  assert updated["branches"]["E"]["network"]["r_ohm"] == pytest.approx(b["network"]["r_ohm"])
  data["geometry"]["links"].pop()
  source.write_text(json.dumps(data))
  assert cli("build").returncode != 0


def test_identical_field_replay_including_vtu_and_thread_restoration():
  import ngsolve as ng
  from texsys_datacenter.field_exchange import vtu, serial_fields

  before = ng.GetNumThreads()

  def run():
    fields = {}

    def sink(tag):
      def save(mesh, samples):
        fields[tag] = vtu(mesh, samples)

      return save

    return evaluate_services(case(), sink), fields

  first = run()
  assert first == run() and set(first[1]) == {"W", "E"}
  with pytest.raises(RuntimeError), serial_fields():
    raise RuntimeError("abort")
  assert ng.GetNumThreads() == before
