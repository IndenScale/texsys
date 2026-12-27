"""Native SDL to a paper network. Project through explicitly contracted series nodes.
Supplementary valve trains, controls and incomers stay separate from the as-modelled net.
"""

import copy
from texsys.evidence import canonical_digest
from texsys.formal import _check_schema, _check_semantics
from .graph import require, chain, check_book


def expand_instances(book, instances):
  """Expand only additive map/list entries, keyed by stable SDL ids. No template evaluation."""
  sheets = {s["id"]: s for s in book["sheets"]}

  def substitute(v, tag):
    if isinstance(v, str):
      return v.replace("{id}", tag)
    if isinstance(v, list):
      return [substitute(i, tag) for i in v]
    if isinstance(v, dict):
      result = {substitute(k, tag): substitute(i, tag) for k, i in v.items()}
      require(len(result) == len(v), "BOOK.SDL", tag, "ambiguous template")
      return result
    return v

  def insert(target, fields, tag):
    for key, value in fields.items():
      if key not in target:
        target[key] = value
      elif isinstance(value, list) and isinstance(target[key], list):
        target[key].extend(value)
      elif isinstance(value, dict) and isinstance(target[key], dict):
        require(not target[key].keys() & value.keys(), "BOOK.SDL", tag, f"duplicate template key in {key}")
        target[key].update(value)
      else:
        require(False, "BOOK.SDL", tag, f"cannot replace {key}")

  for rule in book.pop("instances", []):
    matches = sorted(t for t, item in instances.items() if item["component"] == rule["component"])
    require(matches, "BOOK.SDL", rule["component"], "no instances match")
    for tag in matches:
      instance = substitute(rule, tag)
      insert(book, {"objects": instance["objects"]}, tag)
      for sid, extra in instance["sheets"].items():
        require(
          sid in sheets
          and extra.keys() <= {"project", "taps", "points", "streams", "tags", "feeders", "cross", "links"},
          "BOOK.SDL",
          sid,
          "invalid instance sheet or parameter",
        )
        sheet = sheets[sid]
        if "project" in extra:
          spec = extra.pop("project")
          require(
            "project" in sheet and spec.keys() <= {"alias", "before", "after", "tails", "media"},
            "BOOK.SDL",
            sid,
            "unsupported projection fields",
          )
          insert(sheet["project"], spec, tag)
        insert(sheet, extra, tag)


def project_sdl(source, model):
  book = copy.deepcopy(source)
  errors = _check_schema(model, "system.sdl.json") or _check_semantics(model, "system.sdl.json")
  require(not errors, "BOOK.SDL", "model", str(errors[:1]))
  comps = model["components"]
  root = comps[model["root"]]
  expand_instances(book, root.get("instances", {}))
  objs = book["objects"]
  book["model_digest"] = canonical_digest(model)
  for sheet in book["sheets"]:
    if "project" not in sheet:
      continue
    cfg = sheet.pop("project")
    sid = sheet["id"]

    def ok(cond, reason):
      require(cond, "BOOK.SDL", sid, reason)

    ok("links" not in sheet, "cannot author both projected and explicit edges")
    net = cfg["medium"]
    links = []
    pins = {}
    for i, c in enumerate(root.get("connections", [])):
      a, pa = c["from"].split(".")
      b, pb = c["to"].split(".")

      def endpoint(t, p):
        return comps[root["instances"][t]["component"]]["ports"][p]

      aa = endpoint(a, pa)
      bb = endpoint(b, pb)
      if net == "liquid":
        if aa["kind"] not in {"fws", "tcs"}:
          continue
        ok(sheet["profile"] == "LIQUID" and (a, b) not in pins, "ambiguous liquid interface")
        pins[a, b] = [pa, pb]
      elif aa["kind"] != net:
        continue
      ok(aa["kind"] == bb["kind"] and aa["direction"] != "in" and bb["direction"] != "out", "port type or direction")
      links.append((a, b, [c.get("id", str(i))]))
    ok(links, "no projected medium " + net)
    ids = {t for a, b, _ in links for t in [a, b]}
    for hidden in cfg.get("contract", []):
      incoming = [edge for edge in links if edge[1] == hidden]
      outgoing = [edge for edge in links if edge[0] == hidden]
      ok(len(incoming) == len(outgoing) == 1 and hidden not in objs, "only implicit series points may collapse")
      a, _, x = incoming[0]
      _, b, y = outgoing[0]
      ok(a != b, "cannot collapse a cycle")
      links = [edge for edge in links if hidden not in edge[:2]] + [(a, b, x + y)]
    visible = {t for a, b, _ in links for t in [a, b]}
    alias = cfg.get("alias", {})
    ok(
      set(alias) <= visible and len({alias.get(t, t) for t in visible}) == len(visible), "ambiguous projection identity"
    )
    ok(set(cfg.get("before", {})) | set(cfg.get("after", {})) <= visible, "orphan train")
    sheet["origin"] = {
      "medium": net,
      "contract": cfg.get("contract", []),
      "alias": alias,
      "incoming": cfg.get("incoming", []),
      "tails": cfg.get("tails", {}),
    }
    sheet["links"] = []
    sheet["trace"] = []
    added = set()
    for a, b, src in sorted(links):
      after = cfg.get("after", {}).get(a, [])
      before = cfg.get("before", {}).get(b, [])
      extra = after + before
      ok(
        all(t in objs and t not in ids and objs[t]["basis"] == "?" and t not in added for t in extra),
        "supplementary fittings must be distinct trial objects",
      )
      added.update(extra)
      left, r = alias.get(a, a), alias.get(b, b)
      path = [left, *extra, r]
      ok(all(v in objs for v in path), str(path))
      m = cfg.get("media", {}).get(a + ">" + b, cfg.get("default", "W"))
      if net == "liquid":
        ok(not extra and [a, b] == [left, r] and not cfg.get("contract"), "use explicit wet interfaces")
        m = {"supply": "FWS-S", "facility_out": "FWS-R", "tcs_supply": "TCS-S"}.get(pins[a, b][0], "TCS-R")
      sheet["links"] += chain(path, m)
      row = dict(path=path, source=src, endpoints=[a, b])
      if net == "liquid":
        row["ports"] = pins[a, b]
      sheet["trace"].append(row)
    for root_tag, tail in cfg.get("tails", {}).items():
      ok(
        sheet["profile"] == "SLD"
        and root_tag in visible
        and not any(t[0] == root_tag for t in links)
        and tail
        and all(t not in ids and objs[t]["basis"] == "?" for t in tail),
        "load extension must start at model sink",
      )
      sheet["links"] += chain([alias.get(root_tag, root_tag), *tail], "AC")
    if cfg.get("incoming"):
      path = cfg["incoming"]
      ok(
        sheet["profile"] == "SLD"
        and path[-1] in visible
        and not set(path[:-1]) & ids
        and all(objs[t]["basis"] == "?" for t in path[:-1]),
        "incomer must lead into model and be declared hypothetical",
      )
      sheet["links"] += chain(path, "AC")
    ok(set(cfg.get("media", {})) <= {a + ">" + b for a, b, _ in links}, "unused medium override")
  if "water_balance" in book:
    from .thermal_projection import bind_balance

    bind_balance(book, model)
  check_book(book)
  return book
