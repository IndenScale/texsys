"""Independent IPC connectivity audit and adversarial probes of the frozen native reader outputs."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import re
import sys
from zipfile import ZipFile
from lxml import etree
import networkx as nx

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[2] / "tools" / "environment_factory"
sys.path[:0] = [str(FACTORY), str(FACTORY / "native"), str(HERE.parents[2] / "src")]
from circuits import observable, drc_gate  # noqa: E402
from intake import digest, encode, file_sha, write  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402
from texsys.strict_json import load, loads  # noqa: E402

MAX_XML = 456 * 1024 * 1024
PAIRS = {"M": ("second_m", "dev-m2"), "N": ("holdout_n", "test-n")}


def exchange_graph(archive):
  """Traverse copper pads by ancestor paths. Infer every series connection from degree, without a key placer."""
  if archive.getinfo("board.xml").file_size > MAX_XML:
    raise ValueError("Oversize exchange file")
  parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
  with archive.open("board.xml") as s:
    tree = etree.parse(s, parser)
  copper = {x.get("name") for x in tree.iter("{*}Layer") if x.get("layerFunction") == "CONDUCTOR"}
  parts = Counter(x.get("refDes").removeprefix("CMP:") for x in tree.iter("{*}Component"))
  graph = nx.Graph()
  for el in tree.iter("{*}PinRef"):
    path = list(el.iterancestors())
    layer = next((n.get("layerRef") for n in path if etree.QName(n).localname == "LayerFeature"), None)
    name = next((n.get("net") for n in path if etree.QName(n).localname == "Set"), None)
    if not name or layer not in copper:
      continue
    ref = el.get("componentRef").removeprefix("CMP:")
    name = name.removeprefix("NET:")
    pad = el.get("pin").removeprefix("PIN:")
    if not name:
      continue
    vertex = ("part", ref)
    net = ("net", name)
    if not graph.has_edge(vertex, net):
      graph.add_edge(vertex, net, pins=set())
    graph[vertex][net]["pins"].add(pad)
  return parts, graph


def series(parts, g):
  """Recover *all* possible triples, including series-like components outside the declared switch population."""
  xs = defaultdict(list)
  for (role, ref), n in g.degree:
    if role != "part" or n != 2 or not re.match(r"^D\d", ref) or parts[ref] != 1:
      continue
    diode = ("part", ref)
    for middle in g[diode]:
      if g.degree[middle] != 2:
        continue
      switch = next(x for x in g[middle] if x != diode)
      if g.degree[switch] != 2 or parts[switch[1]] != 1:
        continue
      x = next(a for a in g[switch] if a != middle)
      y = next(a for a in g[diode] if a != middle)
      bank = [(switch, x), (switch, middle), (diode, middle), (diode, y)]
      if (
        x == y
        or min(g.degree[x], g.degree[y]) < 2
        or any(len(g[a][b]["pins"]) != 1 or "" in g[a][b]["pins"] for a, b in bank)
      ):
        continue
      if any(len(set.union(*(g[k][u]["pins"] for u in g[k]))) != 2 for k in (switch, diode)):
        continue
      xs[switch[1]].append((ref, middle[1], x[1], y[1]))
  return xs


def independent(archive, approved):
  parts, g = exchange_graph(archive)
  candidates = series(parts, g)
  a = {i["switch"]: (i["series"], i["junction"], *i["ends"]) for i in approved}
  mismatch = {ref: candidates.get(ref, []) for ref, t in a.items() if candidates.get(ref) != [t]}
  extra = [k for k in candidates if k not in a]
  unresolved = {k: parts[k] for k in parts if k not in candidates and re.match(r"^(?:K|KEY|KS|S|SW|MX)\d", k)}
  findings = {}
  if "drc.json" in archive.namelist():
    d = loads(archive.read("drc.json").decode("utf-8"))
    findings = {
      "open": len(d["unconnected_items"]),
      "errors": sum(x.get("severity") == "error" for role in ("violations", "unconnected_items") for x in d[role]),
      "other": {
        k: len(v) for k, v in d.items() if isinstance(v, list) and k not in ("violations", "unconnected_items")
      },
    }
  return dict(
    connected_nodes=g.number_of_nodes(),
    pad_incidence=g.number_of_edges(),
    accepted=len(a),
    reverse_paths=len(candidates),
    matched=len(a) - len(mismatch),
    mismatch=mismatch,
    other_paths=sorted(extra),
    unresolved=unresolved,
    drc=findings,
  )


def faults(original, e):
  example = e["contacts"][0]
  a, b = example["switch"], example["series"]
  x, y = example["ends"]
  other = e["contacts"][1]["switch"]

  def model():
    return deepcopy(original)

  yield "unchanged", original, True
  p = model()
  p["placement"].reverse()
  p["ipc"]["components"].reverse()
  for ref in (a, b):
    p["ipc"]["edges"][ref].reverse()
  yield "input_order", p, True
  p = model()
  p["drc"]["severity"]["error"] = 1024
  p["drc"]["unconnected"] = 128
  yield "logical_with_bad_tracks", p, True
  p = model()
  p["matrix"]["switches"].remove(a)
  yield "lost_contact", p, False
  p = model()
  p["matrix"]["switches"].append(a)
  yield "duplicate_contact", p, False
  p = model()
  p["matrix"]["by_ref"][a] = []
  yield "absent_series", p, False
  p = model()
  p["matrix"]["by_ref"][a] = [b, b]
  yield "multiple_series", p, False
  p = model()
  p["matrix"]["by_ref"][other] = [b]
  yield "reused_series", p, False
  p = model()
  p["matrix"]["by_ref"][a], p["matrix"]["by_ref"][other] = p["matrix"]["by_ref"][other], p["matrix"]["by_ref"][a]
  yield "swapped_role", p, False
  p = model()
  p["matrix"]["lines"][x].remove(a)
  yield "dropped_end", p, False
  p = model()
  p["matrix"]["lines"][y].append(a)
  yield "repeated_incidence", p, False
  p = model()
  p["matrix"]["direct"] = True
  yield "common_return", p, False
  p = model()
  p["export"]["code"] = 1
  yield "failed_exchange", p, False
  p = model()
  p["ipc"]["revision"] = "A"
  yield "wrong_exchange", p, False
  p = model()
  p["ipc"]["components"].append(next(v for v in p["ipc"]["components"] if v[0] == a))
  yield "ambiguous_ref", p, False
  p = model()
  next(v for v in p["placement"] if v["ref"] == b)["side"] = "invalid"
  yield "other_side", p, False
  p = model()
  p["placement"].append(dict(ref="TEST", pads=[["1", example["junction"]]]))
  yield "third_tap", p, False
  p = model()
  next(v for v in p["placement"] if v["ref"] == b)["pads"].append(["7", "unbound"])
  yield "new_pad", p, False
  for k, ref in enumerate((a, b)):
    p = model()
    del p["ipc"]["edges"][ref]
    yield "missing_witness_" + str(k), p, False
    p = model()
    p["ipc"]["edges"][ref][0][1] = "wire-not-in-api"
    yield "contradictory_wire_" + str(k), p, False
    p = model()
    p["ipc"]["edges"][ref][0][0] = "9999"
    yield "contradictory_pad_" + str(k), p, False


def run_controls(report, e):
  out = {}
  for label, record, expected in faults(report, e):
    reason = None
    try:
      _, projection = observable(record)
      verdict = projection == e
    except Outside as exc:
      reason = str(exc)
      verdict = False
    if not verdict and reason is None:
      raise ValueError("Equivalent mutation changed source facts")
    out[label] = [expected, verdict, reason]
  return out


def gate_controls():
  ok = {"unconnected": 0, "severity": {"warning": 6}}
  result = {}
  for name, raw, expect in [
    ("complete", dict(drc=ok, check={"code": 0}), "pass"),
    ("severity", dict(drc=dict(ok, severity={"error": 1}), check={"code": 0}), "fail"),
    ("unrouted", dict(drc=dict(ok, unconnected=1), check={"code": 0}), "fail"),
    ("timeout", dict(drc=ok, check={"code": 124}), "error"),
    ("missing", dict(check={"code": 0}), "error"),
    ("unknown", dict(drc=dict(ok, severity={"other": 1}), check={"code": 0}), "indeterminate"),
  ]:
    result[name] = [expect, drc_gate(raw)]
  return result


def run(base, dest):
  rows = {}
  tests = {}
  for name, (observed, verdict) in PAIRS.items():
    original = load(HERE.parent / "evidence/transfer-6" / (name + ".json"))
    if original["semantic_digest"] != load(base / verdict / "report.json")["semantic_digest"]:
      raise ValueError("Substituted report")
    snapshot = load(base / observed / "readback.json")
    if original["observations"] != file_sha(base / observed / "readback.json"):
      raise ValueError("Changed observation")
    for k, item in sorted(original["subjects"].items()):
      target = base / observed / k
      if snapshot["items"][k]["files"] != {p.name: file_sha(p) for p in target.iterdir()}:
        raise ValueError("Changed native output")
      if item["stage"] == "error":
        rows[k] = dict(state="error", reasons=item["blockers"])
        continue
      report = load(target / "report.json", max_bytes=48 * 1024**2)
      if report["source"] != file_sha(base / "boards" / (k + ".kicad_pcb")):
        raise ValueError("Changed source")
      approved = []
      if item["stage"] == "verified":
        data = load(base / verdict / k / "source.json")
        facts, e = observable(report)
        if e != data["evidence"] or facts != data["facts"] or digest(encode(e)) != data["lineage"]["evidence"]:
          raise ValueError("Unbound graph")
        approved = e["contacts"]
        tests[k] = run_controls(report, e)
      with ZipFile(target / "outputs.zip") as z:
        result = independent(z, approved) if "board.xml" in z.namelist() else {"state": "no_ipc"}
      if "drc" in result and result["drc"]:
        reference = result["drc"]
        if reference["open"] != report["drc"]["unconnected"] or reference["errors"] != report["drc"]["severity"].get(
          "error", 0
        ):
          raise ValueError("Native severity disagreement")
      rows[k] = dict(status=item["stage"], reasons=item["blockers"], **result)
  gates = gate_controls()
  bad = {k: [id for id, (a, b, why) in cases.items() if a != b] for k, cases in tests.items()}
  counts = Counter((a, b) for cases in tests.values() for a, b, _ in cases.values())
  total = dict(
    accepted=sum(v.get("accepted", 0) for v in rows.values()),
    matched=sum(v.get("matched", 0) for v in rows.values()),
    boards=len(rows),
    checked=len(tests),
    gate_error=sum(a != b for a, b in gates.values()),
    expected_admissions=counts[(True, True)] + counts[(True, False)],
    expected_blocks=counts[(False, True)] + counts[(False, False)],
    false_admission=counts[(False, True)],
    false_block=counts[(True, False)],
  )
  write(
    dest,
    dict(
      report=total,
      reader=file_sha(FACTORY / "native" / "circuits.py"),
      audit=file_sha(Path(__file__)),
      rows=rows,
      controls=tests,
      mismatches={k: v for k, v in bad.items() if v},
      gates=gates,
    ),
  )
  print(total)
  return int(any(bad.values()) or total["gate_error"] or total["accepted"] != total["matched"])


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("base", type=Path)
  parser.add_argument("dest", type=Path)
  args = parser.parse_args()
  raise SystemExit(run(args.base, args.dest))
