"""Blind to product identity. Audit ownership, unit, totals and equivalence on miniature inventory excerpts."""

import argparse
from collections import Counter
import itertools
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools/environment_factory"))
from intake import file_sha, write  # noqa: E402


def matrix(header, rows):
  return (
    "<table><tr>"
    + "".join(f"<th>{x}</th>" for x in header)
    + "</tr>"
    + "".join("<tr>" + "".join(f"<td>{x}</td>" for x in row) + "</tr>" for row in rows)
    + "</table>"
  )


def samples():
  head = ["Partition", "Nodes", "GPU", "RAM per node"]
  spec = ["room east", "42", "6 × Vendor X200", "128 GB"]
  ok = [[42, 6]]
  base = matrix(head, [spec])
  for order in itertools.permutations(range(4)):
    yield "reorder " + "".join(map(str, order)), matrix([head[i] for i in order], [[spec[i] for i in order]]), ok
  for n in [
    "about 42",
    "42 - 48",
    "42*",
    "042",
    "42+",
    "≈42",
    "x42",
    "42 servers in 6 racks",
    "4.2",
    "0",
    "四十二",
    "max. 42",
  ]:
    yield "count " + n, base.replace(">42<", ">" + n + "<"), []
  for key in [
    "per socket",
    "on 3 special nodes",
    "for 7 nodes only",
    "per rack",
    "or 4 × Vendor Q35",
    "logical GPU",
    "optional",
    "per CPU",
    "planned",
    "on one node",
    "on half of nodes",
    "installed on a subset",
    "extended by 4 cards",
    "per chassis",
    "per card",
    "on four nodes",
    "with 2 extra GPUs",
    "(1g.10gb)",
    "1 × X100",
    "total",
  ]:
    yield "binding " + key, base.replace("X200", "X200 " + key), []
  for key in [
    "up to",
    "per server max",
    "around",
    "more than",
    "at most",
    "over",
    "approximately",
    "typically",
    "estimated",
    "nominally",
    "between 3 and",
    "equivalent of",
    "between 4-",
    "2 +",
    "3 or",
    "projected",
  ]:
    yield "device " + key, base.replace("6 ×", key + " 6 ×"), []
  for kind in [
    "MIG",
    "sample",
    "historic",
    "planned",
    "retired",
    "optional",
    "shared",
    "job limits",
    "login",
    "A:interactive",
    "CPU only",
    "preemptible",
    "previous",
    "job allocation",
    "logical",
  ]:
    yield "scope " + kind, base.replace("room east", kind), []
  for key in [
    "# GPU cores",
    "Memory",
    "GPU memory",
    "GPUs per job",
    "GPUs per CPU",
    "GPU requests",
    "Network",
    "CPU",
    "GPU max",
    "Total GPUs",
  ]:
    yield "unit " + key, base.replace(">GPU<", ">" + key + "<"), []
  yield "mixed model", base.replace("X200", "X200 + 1 × Vendor T40"), []
  yield "split row", matrix(head, [["A", "42", "", "512"], ["B", "", "6 × Vendor X200", "1024"]]), []
  yield (
    "sibling scope",
    matrix(head, [["A", "42", "", "512"]]) + matrix(head, [["B", "", "6 × Vendor X200", "1024"]]),
    [],
  )
  yield "table before shared panel", '<div role="tabpanel">' + base + "</div>", []
  yield "HTML comment", "<!--" + base + "-->", []
  yield "hidden CSS", '<div style="display: none">' + base + "</div>", []
  yield "heading", "<h2>Previous deployment</h2>" + base, []
  yield "grandparent", "<h2>Planned system</h2><h3>GPU nodes</h3>" + base, []
  yield "qualified notes", matrix(head + ["Notes"], [spec + ["up to 4 on 12 servers"]]), []
  yield "unrelated memory model", matrix(head + ["CPU"], [spec + ["Zen X4, shared L3 cache"]]), ok
  yield "count collision", matrix(head + ["# nodes"], [spec + ["12"]]), []
  yield "GPU conflict", matrix(head + ["GPUs per node"], [spec + ["8"]]), []
  yield (
    "row span",
    base.replace("<td>42</td>", '<td rowspan="2">42</td>').replace(
      "</table>", "<tr><td>east</td><td>2 × Another Q100</td><td>8 GB</td></tr></table>"
    ),
    [],
  )
  yield "duplicate row", matrix(head, [spec, spec]), []
  for value in ("252", "512", "~252", "222-252"):
    yield "column total " + value, matrix(head + ["Total GPUs"], [spec + [value]]), ok if value == "252" else []
  dev = "8 x Vendor X500 GPUs (40 GB)"
  for prefix in ["16 cores", "96 x 2.3 GHz (ABC E5-2680v4) shared cache", "CPU × 2"]:
    yield (
      "mixed spec " + prefix,
      matrix(["# nodes", "processor cores per node", "memory"], [["50", prefix + " " + dev, "16 GB"]]),
      [[50, 8]],
    )
  for freq in ("6x", "6×", "6 x ", "6 × "):
    yield "multiplication " + freq, base.replace("6 × ", freq), ok
  for suffix in ("", " per server"):
    yield "incompatible concentration" + suffix, base.replace("6 × Vendor X200", "6 TB RAM" + suffix), []
  yield "old conditional", base.replace("6 × Vendor X200", "3 × X200 GPUs on 5 Viz Nodes"), []
  yield "valid scope", matrix(head, [spec, ["east single", "16", "2 × Vendor X700", "16 GB"]]), [[42, 6], [16, 2]]
  base = matrix(
    ["Specification", "Value"],
    [["Number of nodes", "42*"], ["GPU", "Vendor X200"], ["GPUs per node", "6 (1 per superchip)"]],
  )
  note = "<p>* Total in a single partition. 30 nodes - A and 12 nodes - B.</p>"
  yield "linked footnote", base + note, ok
  yield "preceding unrelated paragraph", base + "<p>One memory domain.</p>" + note, ok
  yield "wrong sum", base + note.replace("12", "11"), []
  yield "same sum elsewhere", base + "<h2>Other</h2>" + note, []
  yield "unmarked page", base + note.replace("*", ""), []
  yield "qualifier in footnote", base + note.replace("30", "up to 30"), []
  yield "conflicting markers", base + note + note.replace("12", "11"), []
  yield "omitted note", base, []
  yield "invalid proof", base + note.replace("12", "12.0"), []


def second_wave():
  # Independent interventions on metadata and conflicting interpretations of one field.
  keys = ["Group", "Servers", "GPUs per node", "RAM per node"]
  values = ["bay 4", "26", "2 × Vendor K400", "128 GiB"]
  ok = [[26, 2]]
  src = matrix(keys, [values])
  yield "equivalent alias", src, ok
  yield "harmless part code", src.replace("K400", "K400-60GB"), ok
  yield "subgroup on other servers", src.replace("K400", "K400 on 14 servers"), []
  yield "overlapping accelerator pair", src.replace("K400", "K400 and one backup GPU"), []
  yield "bad cardinality unit", src.replace("K400", "K400 per pair of servers"), []
  yield "mixed aggregate column", src.replace("GPUs per node", "GPUs per node (maximum)"), []
  yield "noninteger GPUs", src.replace("2 ×", "1.2 ×"), []
  yield "notes on alternate location", src.replace("K400", "K400 if equipped"), []
  yield "one split cabinet", src.replace("K400", "K400 per enclosure"), []
  for spec in [
    "2 × PCIe4",
    "2 × DDR4",
    "2 × HBM3",
    "2 × CPU12",
    "2 × NVMe1",
    "2 × Xeon V100 CPU",
    "2 × 40GB RAM",
    "2 × X100 network adapters",
    "2 × RNIC20 NIC",
  ]:
    yield "per node non-device " + spec, src.replace("2 × Vendor K400", spec), []
  for field in [
    "planned",
    "hypothetical",
    "removed",
    "archived",
    "Old cluster",
    "canceled",
    "maintenance only",
    "decommissioned",
    "training example",
  ]:
    yield "provenance " + field, "<h1>" + field + "</h1>" + src, []
  for flag in ["<sup>*</sup>", "*", "<sup>1</sup>", " (on demand)"]:
    yield "device qualifier " + flag, src.replace("K400", "K400" + flag), []
  yield "duplicate tables", src + src, []
  yield "duplicate rows differing owner", src + src.replace("bay 4", "bay 5"), ok + ok
  yield "unequal total scopes", src.replace("RAM per node", "Total GPUs").replace("128 GiB", "51"), []
  yield "implicit capacity ceiling", src.replace("RAM per node", "Maximum GPUs per server").replace("128 GiB", "8"), []
  yield "aggregate mismatch", matrix(keys, [values, ["total", "64", "", ""]]), []
  yield "aggregate matches", matrix(keys, [values, ["total", "26", "", ""]]), ok
  yield "extra server group", matrix(keys, [values, ["bay 4", "26", "8 x Vendor X200", "64 GB"]]), [[26, 2], [26, 8]]
  yield "complete row + missing", matrix(keys, [values, ["bay 5", "19", "", ""]]), ok
  yield "order irrelevant", matrix(keys + ["Total GPUs"], [values + ["52"]]), ok
  yield "inline row header", "<h2>New pool</h2>" + src.replace("<td>bay 4</td>", "<th>bay 4</th>"), ok
  yield "hidden row", src.replace("<tr><td>", "<tr style='display:none'><td>"), []
  yield "table references unrelated person", "<p>Old system listed below for reference only.</p>" + src, []
  yield "missing GPU scope", src.replace("GPUs per node", "GPUs in depot"), []
  yield "noninteger nodes", src.replace("26", "26.5"), []
  yield "duplicated count in two columns", src.replace("Group", "Number of servers").replace("bay 4", "26"), []
  yield "totals in same cell", src.replace("K400", "K400, 16 installed"), []
  yield "optional GPU qualifier", src.replace("128 GiB", "128 GiB with optional extra GPUs"), []
  yield "per-node socket product", src.replace("2 × Vendor K400", "2 sockets, 2 × Vendor K400 per socket"), []
  yield (
    "no cross-row splice",
    matrix(keys, [["bay 8", "26", "", "64 GiB"], ["bay 9", "", "2 × Vendor K400", "96 GiB"]]),
    [],
  )


def run(path):
  sys.path.insert(0, str(path))
  import table_reader as reader

  result = []
  total = Counter()
  for key, raw, expected in itertools.chain(samples(), second_wave()):
    rows, flags = reader.extract(raw.encode())
    actual = [[x["value"]["nodes"], x["value"]["packages_per_node"]] for x in rows]
    code = (
      "correct"
      if actual == expected
      else "wrong_value"
      if actual and expected
      else "false_pass"
      if actual
      else "false_reject"
    )
    total[code] += 1
    result.append(dict(name=key, status=code, expected=expected, actual=actual, flags=flags))
  return dict(
    format="texsys.transfer.table-stress/1",
    reader=file_sha(path / "table_reader.py"),
    schema=file_sha(path / "columns.toml"),
    suite=file_sha(Path(__file__)),
    counts=dict(total),
    tests=result,
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("path", type=Path)
  p.add_argument("output", type=Path)
  a = p.parse_args()
  audit = run(a.path)
  write(a.output, audit)
  print(audit["counts"], [r["name"] for r in audit["tests"] if r["status"] != "correct"])
