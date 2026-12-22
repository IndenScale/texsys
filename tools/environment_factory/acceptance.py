"""Non-product controls for source roles, units, source joins, quality and admission decisions."""

import copy
from pathlib import Path
import tempfile
import unittest

from intake import configure
import contacts
import ground
import locate
import predict
from intake import digest, encode, file_sha
import resources

configure()

from texsys.environments.contracts import bind, Outside, recipes  # noqa: E402


def extract_html(s):
  with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "raw.html"
    path.write_text(s)
    e = resources.Evidence()
    result = resources.html(path, e)
  return result, e.flags


def extract_plant(s):
  lines = [
    (f"page[{n}]/line[{i}]", txt.strip())
    for n, p in enumerate(s.split("||"), 1)
    for i, txt in enumerate(p.strip().splitlines())
    if txt.strip()
  ]
  e = resources.Evidence()
  return resources.plant(lines, e), e.flags


class TestScopes(unittest.TestCase):
  def test_total_does_not_use_capacity_per_cabinet(self):
    sample = """<p>The system has 16 racks, each with 128 compute nodes and a total of 2,048 compute nodes.
    Each node contains 4 AMD MI660X processors and there are 8 GCDs per node.</p>"""
    self.assertEqual(extract_html(sample)[0]["compute_pool"]["aggregate_packages"], 8192)
    self.assertFalse(extract_html(sample.replace("2,048", "2,047"))[0])
    self.assertFalse(extract_html(sample.replace("4 AMD MI660X processors", "8 separate GPUs"))[0])

  def test_prose_does_not_join_unrelated_totals(self):
    sample = """<p>The system has 122 compute nodes.</p><h2>Other university</h2><p>Each node has 8 GPUs.</p>"""
    self.assertFalse(extract_html(sample)[0])
    self.assertFalse(extract_html("<p>The next planned system has 9,600 GPUs and 1,200 compute nodes.</p>")[0])

  def test_phase_ownership_and_extrapolation(self):
    template = """<p>Array Phase {phase} consists of {count} nodes. Each node has four NVIDIA GPUs.
    In total, there are {total} NVIDIA GPUs.</p>"""
    a = template.format(phase=1, count=40, total=160)
    b = template.format(phase=2, count=80, total=320)
    data = extract_html(a + b)[0]
    self.assertEqual([d["nodes"] for d in data["compute_pool"]], [40, 80])
    self.assertEqual(len(list(recipes(data))), 2)
    self.assertFalse(extract_html(a.replace("160", "180"))[0])
    self.assertFalse(extract_html(a + b.replace("Phase 2", "Phase 1"))[0])

  def test_two_column_tables_are_isolated(self):
    t = """<table><tr><th>Models</th><td>{model}</td></tr>
    <tr><td>Nodes</td><td>{nodes}</td></tr><tr><td>Accelerators/node</td><td>{cards}</td></tr></table>"""
    a = t.format(model="A", nodes=300, cards="6x PCIe")
    b = t.format(model="B", nodes=500, cards="(none)")
    self.assertEqual(extract_html(a + b)[0]["compute_pool"][0]["aggregate_packages"], 1800)
    self.assertFalse(extract_html(a.replace("6x PCIe", "6x logical GPUs"))[0])

  def test_unrelated_fractions_and_missing_duty(self):
    s = "IT Load 1.4 MW\n75% Liquid\nCooling Topology\n25% Air"
    self.assertEqual(extract_plant(s)[0]["heat_split"]["it_kw"], 1400)
    for bad in (
      s.replace("25%", "26%"),
      s.replace("Topology", "Advertisement"),
      s.replace("MW", "MVA"),
      s.replace("IT Load", "Rack IT Load"),
      s.replace("75%", "||75%"),
    ):
      self.assertFalse(extract_plant(bad)[0], bad)

  def test_active_and_apparent_power(self):
    s = """IT load 400 kW
    IT power path 2+1
    IT space UPS capacity, per powertrain 0.25 MW
    Number of 100 kW computation racks 4 racks
    Number of racks 4 racks"""
    self.assertEqual(extract_plant(s)[0]["plant"]["ups_kw"], 250)
    for bad in (
      s.replace("0.25 MW", "250 kVA"),
      s.replace("400", "401"),
      s.replace("4 racks", "3 racks"),
      s.replace("400", "400 – 460"),
      s.replace("2+1", "3+2"),
      s.replace("0.25 MW", "199 kW"),
    ):
      self.assertFalse(extract_plant(bad)[0], bad)

  def test_assignment_uses_two_keys_not_order(self):
    s = """IT load 300 kW
    Number of 50 kW test racks 6 racks||
    IT load 400 kW
    Number of 100 kW test racks 4 racks||
    OVERVIEW North South Unit
    Data center IT capacity 400 300 kW
    IT SPACE North South Unit
    Number of racks 4 6 racks
    IT power path 3 makes 2 -
    IT space UPS capacity, per powertrain 300 200 kW"""
    p = extract_plant(s)[0]["plant"]
    self.assertEqual([v["distribution"][0]["kw"] for v in p], [100, 50])
    self.assertEqual([v["ups_kw"] for v in p], [300, 200])
    self.assertFalse(extract_plant(s.replace("4 6 racks", "6 4 racks"))[0])
    self.assertFalse(extract_plant(s.replace("SPACE North South", "SPACE South North"))[0])

  def test_logical_coverage_is_not_design_space(self):
    site = contacts.checked(1, 4, [[0, 0], [0, 1], [0, 2], [0, 3]])
    site.update(layout="injected", variant="known", scan="logical")
    with self.assertRaises(Outside):
      bind("fixture", {"matrix": site})
    paired = copy.deepcopy(site)
    paired["rows"] = 2
    paired["sites"][0] = [1, 1]
    self.assertEqual(bind("fixture", {"matrix": paired})["study"]["frame_limit"], 5)

  def test_contact_uniqueness(self):
    for entries in ([[0, 0], [0, 0]], [[-1, 0]], [[1, 2]], [[True, 1]]):
      with self.assertRaises(contacts.Unsupported):
        contacts.checked(2, 2, entries)


class TestLocators(unittest.TestCase):
  @staticmethod
  def group(n=320, p=4, t=1280):
    return dict(nodes=[1, n], per=[1, p] if p else None, total=[1, t] if t else None)

  def test_three_claims_reconciled(self):
    rows = [
      dict(heading="Accelerators", section=0, text="The system has 320 nodes with 4 GPUs each, a total of 1,280 GPUs.")
    ]
    self.assertEqual(ground.candidate(self.group(), rows)[0], "checked_inventory")
    self.assertEqual(ground.candidate(self.group(p=None), rows)[0], "uniformity_assumption")
    for claim in (self.group(310), self.group(p=8), self.group(t=640), dict(nodes=[2, 320], per=[1, 4], total=None)):
      self.assertIsNone(ground.candidate(claim, rows)[1])
    rows[0]["text"] = rows[0]["text"].replace("1,280", "1,290")
    self.assertIsNone(ground.candidate(self.group(t=1290), rows)[1])
    self.assertIsNone(ground.candidate(self.group(t=None), rows)[1])

  def test_scope_and_kind_boundaries(self):
    for text in (
      "The system will have 320 nodes with 4 GPUs each, a total of 1,280 GPUs.",
      "There are 320 nodes with 4 CPUs and a total of 1,280 GPUs.",
      "The system has 320 nodes with 4 logical GPUs and a total of 1,280 GPUs.",
      "There are 320 nodes per rack with 4 GPUs and a total of 1,280 GPUs.",
      "There are 320 storage nodes with 4 GPUs and a total of 1,280 GPUs.",
      "There are 2,320 nodes with 4 GPUs and a total of 1,280 GPUs.",
    ):
      self.assertIsNone(ground.candidate(self.group(), [dict(heading="", text=text, section=1)])[1], text)
    rows = [
      dict(heading="North", section=0, text="120 compute nodes"),
      dict(heading="South", section=1, text="Each node has 6 GPUs."),
    ]
    self.assertIsNone(ground.candidate(dict(nodes=[1, 120], per=[2, 6], total=None), rows)[1])

  def test_cross_tab_vs_unverified_uniformity(self):
    rows = [
      dict(heading="Overview", section=0, text="120 compute nodes. Each node has 6 GPUs."),
      dict(heading="Table", section=1, text="Equipment | Per node | Aggregate // GPUs | 6 | 720"),
    ]
    hint = dict(nodes=[1, 120], per=[2, 6], total=[2, 720])
    self.assertEqual(ground.candidate(hint, rows)[0], "checked_inventory")
    rows[1]["text"] = rows[1]["text"].replace("Aggregate", "TFLOPS")
    self.assertIsNone(ground.candidate(hint, rows)[1])
    self.assertEqual(ground.candidate(dict(nodes=[1, 120], per=[1, 6], total=None), rows)[0], "direct_pair")

  def test_classification_and_drift(self):
    with tempfile.TemporaryDirectory() as folder:
      file = Path(folder) / "source.html"
      file.write_text("<p>120 compute nodes. Each node has six GPUs.</p>")
      packet = locate.packet(file, file_sha(file))
      response = dict(
        format="texsys.locator.output/1",
        model=predict.MODEL,
        engine=predict.MODEL,
        status="ok",
        document=file_sha(file),
        index=packet["index"],
        runner=file_sha(Path(predict.__file__)),
        request=digest(encode(predict.request(packet, predict.MODEL))),
        finish="stop",
        groups=[dict(nodes=[1, 120], per=[1, 6], total=None)],
      )
      record = dict(path=file.name, seal=file_sha(file), source="html")
      data, source = resources.extract(Path(folder), record, response)
      self.assertEqual(source["model"]["grade"], "conditional")
      self.assertEqual(data["compute_pool"][0]["aggregate_packages"], 720)
      response["request"] = "unrelated request"
      with self.assertRaises(ValueError):
        resources.extract(Path(folder), record, response)
      file.write_text("<p>240 compute nodes. Each node has six GPUs.</p>")
      with self.assertRaises(ValueError):
        resources.extract(Path(folder), record)
    for invalid in (
      '{"groups":[],"groups":[]}',
      '{"groups":[{"nodes":[true,1],"per":null,"total":null}]}',
      '{"groups":[], "program":"ignored"}',
      '{"groups":[]} trailing',
    ):
      with self.assertRaises(ValueError):
        predict.parse(invalid)

  def test_watt_precision_and_study_scope(self):
    s = "IT load 701 kW\nRack IT load 12 racks at 58.45kW\nCooling Topology\n45% Air\n55% Liquid"
    data, flags = extract_plant(s)
    self.assertFalse(data)
    self.assertIn("rack_nameplate_sum_differs_from_it", flags)
    self.assertIn("fractional_rack_rating", flags)
    self.assertEqual(resources.watts("58.45", "kW"), 58450)
    with self.assertRaisesRegex(Outside, "insufficient_study_bays"):
      bind("thermal", {"heat_split": dict(it_kw=8000, air_pct=25, liquid_pct=75)})


if __name__ == "__main__":
  unittest.main()
