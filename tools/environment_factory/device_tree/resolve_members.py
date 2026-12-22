"""Reconcile Zephyr EDT nodes, flattened cells and the upstream host mapping without inferring missing nets."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "time_series"))
import series_paths as lib  # noqa:E402
from series_paths import Outside, check, fingerprint, require  # noqa:E402

__all__ = ["lib"]
MATRIX = "zmk,kscan-gpio-matrix"
DIRECT = "zmk,kscan-gpio-direct"
TRANSFORM = "zmk,matrix-transform"
LAYOUT = "zmk,physical-layout"
SCAN = "zmk,kscan"


def positive(value, high=255):
  return type(value) is int and 0 < value <= high


def active(output):
  require(output["status"] == "pass", "zephyr_build")
  require(output["host"]["status"] == "pass", "native_transform")
  require(output["binary"]["status"] == "pass", "flattened_tree")
  host = output["host"]
  selected = output["chosen"]
  nodes = {n["path"]: n for n in output["nodes"] if n["active"] == "okay"}
  check(len(nodes) == sum(n["active"] == "okay" for n in output["nodes"]), "Repeated node path")
  layouts = host["layouts"]
  require(
    set(layouts) == {k for k, n in nodes.items() if LAYOUT in n["tags"]} and len(layouts) == len(set(layouts)),
    "active_layouts",
  )
  name = selected.get(LAYOUT, layouts[0]) if layouts and TRANSFORM not in selected else None
  require(name is None or name in layouts, "layout_selection")
  layout = nodes[name]["values"] if name else {}
  require("zmk,matrix-input" not in selected and not layout.get("input"), "unknown_input_backend")
  scanner = layout.get("kscan") or selected.get(SCAN)
  require(scanner in nodes, "missing_scan")
  scan = nodes[scanner]
  transform = layout.get("transform") if name else selected.get(TRANSFORM, "-")
  all_transforms = {k for k, n in nodes.items() if TRANSFORM in n["tags"]}
  require(
    set(host["transforms"]) == (all_transforms or {"-"}) and transform in host["transforms"], "transform_selection"
  )
  return nodes, name, layout, transform, scan


def wires(scan, host):
  tags = scan["tags"]
  config = scan["values"]
  if MATRIX in tags:
    fields = ["row-gpios", "col-gpios"]
    kind = config.get("diode-direction")
    require(kind in {"row2col", "col2row"}, "unknown_matrix_direction")
  elif DIRECT in tags:
    fields = ["input-gpios"]
    kind = "direct"
  else:
    raise Outside("unsupported_scan")
  addresses = []
  signals = []
  for field in fields:
    pins = config.get(field)
    require(type(pins) is list and positive(len(pins)), "missing_pins")
    for i, pin in enumerate(pins):
      require(pin and pin["status"] == "okay", "disabled_gpio")
      controller = pin["controller"]
      values = pin["parameters"]
      require(
        controller and type(values.get("pin")) is int and 0 <= values["pin"] < 256 and type(values.get("flags")) is int,
        "unresolved_controller",
      )
      addresses.append([scan["path"], field, i, controller, values["pin"], values["flags"]])
      signals.append((controller, values["pin"]))
  resolved = [v for v in host["pins"] if v[0] == scan["path"]]
  require(fingerprint(resolved) == fingerprint(addresses), "controller_readback")
  require(len(signals) == len(set(signals)), "shared_pin")
  dimensions = [len(config[k]) for k in fields]
  if kind == "direct":
    dimensions.insert(0, 1)
  return kind, dimensions, addresses


def lookup(nodes, transform, executable, binary, shape):
  nr, nc = executable["rows"], executable["columns"]
  r0, c0 = executable["row_offset"], executable["col_offset"]
  require(positive(nr) and positive(nc) and all(type(v) is int and 0 <= v < 256 for v in (r0, c0)), "address_width")
  if transform == "-":
    require([nr, nc] == shape and (r0, c0) == (0, 0), "implicit_size")
    codes = [i * 256 + j for i in range(nr) for j in range(nc)]
  else:
    properties = nodes[transform]["values"]
    declared = [properties.get(k) for k in ("rows", "columns", "row-offset", "col-offset")]
    require(fingerprint(declared) == fingerprint([nr, nc, r0, c0]), "transform_readback")
    codes = properties.get("map")
    require(type(codes) is list and len(codes) == binary.get(transform + "/map"), "binary_map")
  require(positive(len(codes), 512) and all(type(p) is int and 0 <= p < 65536 for p in codes), "malformed_transform")
  require(len(set(codes)) == len(codes), "duplicate_position")
  require(all(p >> 8 < nr and p & 255 < nc for p in codes), "outside_declared_grid")
  require(shape[0] + r0 <= nr and shape[1] + c0 <= nc, "offset_overrun")
  inv = {p: i for i, p in enumerate(codes)}
  check(len(executable["positions"]) == nr * nc, "Missing host addresses")
  contacts = []
  for row in range(shape[0]):
    for column in range(shape[1]):
      position = inv.get(256 * (row + r0) + column + c0, -22)
      require(executable["positions"][row * nc + column] == position, "native_map_disagreement")
      if position >= 0:
        contacts.append([position, row, column])
  require(contacts, "unmapped_controller")
  return [nr, nc], codes, [r0, c0], contacts


def member(output):
  nodes, name, layout, transform, scan = active(output)
  host = output["host"]
  binary = output["binary"]["inspected"]
  kind, shape, pins = wires(scan, host)
  size, codes, offset, contacts = lookup(nodes, transform, host["transforms"][transform], binary, shape)
  layers = output["layer_sizes"]
  require(layers and all(width == len(codes) for width in layers.values()), "keymap_span")
  keys = layout.get("keys")
  if keys is not None:
    require(len(keys) == binary.get(name + "/keys"), "physical_readback")
  return dict(
    layout=name,
    scan=scan["path"],
    transform=transform,
    kind=kind,
    shape=shape,
    gpio=pins,
    size=size,
    codes=codes,
    offset=offset,
    layers=layers,
    keys=keys,
    contacts=contacts,
  )


def resolve(parts):
  require(1 <= len(parts) <= 16, "missing_part")
  ref = parts[0]
  for field in ("size", "codes", "layers", "keys"):
    require(all(fingerprint(v[field]) == fingerprint(ref[field]) for v in parts), "inconsistent_" + field)
  # Every index in the common keymap must have one and only one real originating controller.
  owners = Counter(i for v in parts for i, _, _ in v["contacts"])
  require(all(n == 1 for n in owners.values()), "shared_position")
  require(owners.keys() == set(range(len(ref["codes"]))), "missing_position")
  origins = [None] * len(owners)
  sites = [None] * len(owners)
  dims = [0, 0]
  for j, v in enumerate(parts):
    for i, row, col in v["contacts"]:
      sites[i] = [row + dims[0], col + dims[1]]
      origins[i] = [j, row, col]
    dims = [a + b for a, b in zip(dims, v["shape"], strict=True)]
  return dict(members=parts, origins=origins, sites=sites, dimensions=dims)


def fixture(joined):
  # The matrix contract models two orthogonal resources. No fabricated row wires for direct inputs.
  parts = joined["members"]
  require(all(v["kind"] != "direct" for v in parts), "direct_unpaired_input")
  rows, cols = joined["dimensions"]
  return dict(
    rows=rows,
    columns=cols,
    sites=joined["sites"],
    layout="ordered-keymap",
    variant="startup",
    scan="isolated-controllers",
  )


def signed(raw):
  require(type(raw) is int and -32768 <= raw < 2**32, "invalid_physical_number")
  val = raw if raw < 2**31 else raw - 2**32
  require(-32768 <= val < 32768, "physical_cast")
  return val


def shapes(joined):
  sites = joined["sites"]
  layout = joined["members"][0]["keys"]
  require(layout, "missing_physical_keys")
  require(len(layout) == len(sites), "physical_position_count")
  require(all(isinstance(x, list) and len(x) == 7 for x in layout), "incomplete_key")
  groups = [[] for _ in joined["members"]]
  for code, owner, raw in zip(sites, joined["origins"], layout, strict=True):
    w, h, x, y, angle, _, _ = map(signed, raw)
    require(w > 0 and h > 0, "invalid_extent")
    require(angle == 0, "rotated_layout")
    groups[owner[0]].append([*code, 2 * x + w, 2 * y + h, 2 * w, 2 * h])
  # No frame, spacing or angle between independently held parts is assumed.
  for keys in groups:
    left = min(x - w // 2 for _, _, x, _, w, _ in keys)
    top = min(y - h // 2 for _, _, _, y, _, h in keys)
    for key in keys:
      key[2] -= left
      key[3] -= top
    keys.sort()
  return dict(matrix=joined["dimensions"], ticks_per_u=200, variants=groups)


def evidence(key, result, entry):
  """File-addressed links back to selected primary and keymap inputs."""
  verify = result.get("documents", {})
  origin = "/zmk/" + entry["path"] + "/"
  primary = []
  keymaps = []
  for information in result["inputs"]:
    if ": " not in information:
      continue
    label, path = information.split(": ", 1)
    if not path.startswith(origin):
      continue
    if label == "Using keymap file":
      keymaps.append(path)
    if label == ("Found BOARD.dts" if entry["kind"] == "board" else "Found devicetree overlay") and path.endswith(
      (".overlay", ".dts")
    ):
      primary.append(path)
  require(len(keymaps) == 1 and primary, "unresolved_local_inputs")
  files = {path.removeprefix(origin): value for path, value in verify.items() if path.startswith(origin)}
  require(all(path in verify for path in keymaps + primary), "unbound_primary")
  require(all(entry["files"].get(k, {}).get("seal") == v for k, v in files.items()), "unbound_local_include")
  return dict(selection=key, primary=primary, keymap=keymaps[0], local=files, compiled=fingerprint(result))


def project(entry, options, traces, converter):
  claims = {}
  observations = {}
  reasons = Counter()
  check(set(entry["labels"]) == set(options), "Missing declaration")
  for name, registration in options.items():
    keys = registration["targets"]
    audit = dict(targets=keys, required=registration["parts"], members=[])
    claims[name] = audit
    resolved = []
    for target in keys:
      code = (name, target["board"], target["shield"])
      result = traces[code]
      row = dict(input=target, digest=fingerprint(result))
      audit["members"].append(row)
      try:
        check((result["board"], result["shield"]) == code[1:], "Unbound controller")
        part = member(result)
        row.update(state="pass", view=part, source=evidence(target, result, entry))
        resolved.append(part)
      except Outside as exc:
        row.update(state="indeterminate", reason=str(exc))
    try:
      require(keys and len(keys) == len(registration["parts"]), "missing_controller")
      for row in audit["members"]:
        require(row["state"] == "pass", row.get("reason", "unknown_member"))
      joined = resolve(resolved)
      audit.update(origins=joined["origins"], dimensions=joined["dimensions"], sites=joined["sites"])
      facts = converter(joined)
      observations[name] = facts
      audit.update(state="pass", facts=fingerprint(facts))
    except Outside as exc:
      reasons[str(exc)] += 1
      audit.update(state="indeterminate", reason=str(exc))
  check(len(observations) + reasons.total() == len(entry["labels"]), "Missing measurements")
  return claims, observations, dict(reasons)
