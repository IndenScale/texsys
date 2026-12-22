"""A model selects positions, it has no authority to supply a fact or override a conflicting inventory."""

from __future__ import annotations

from pathlib import Path
import re

from intake import digest, encode, file_sha
import locate
import predict
import scope as roles
from resources import WORDS, homogeneous_partition

PROHIBITED = re.compile(
  r"\b(?:up to|at least|more than|approximately|over\s+\d|future|planned|will (?:have|include|be)|"
  r"earlier system|previous generation|benchmark|job sizes?|simulat\w*|virtual|logical|visible devices?|"
  r"Slurm|MIG|GCDs?|tiles?|dies|dual.die|per (?:CPU|socket)|storage nodes?|login nodes?|"
  r"head nodes?|equivalent|upgrad\w*|can host|other (?:systems?|sites?)|for example|ignore previous)\b",
  re.I,
)
UNIT = r"(?:GPUs?|APUs?|accelerators?|superchips?|MI\d{3}\w*|GH\d{3}\w*|GB\d{3}\w*|Hopper|Blackwell)\b"
DEVICE = (
  rf"(?:(?!CPU|cores?|and\b|with\b|GB\b|nodes?\b|MHz\b|TFLOPS|memory\b)[a-zA-Z][()a-zA-Z0-9.+-]*\s+){{0,7}}{UNIT}"
)
SIZE = r"(?:\d{1,3}(?:[, ]\d{3})+|\d+)"
ALLOCATION = re.compile(
  r"\b(?:each|per) (?:[\w-]+\s+){0,3}(?:node|server|DGX)\b|\b(?:node|server)s? "
  r"(?:with|are equipped|have|contain)|\b(?:within|in) each node\b",
  re.I,
)


def number(n, singular=False):
  tokens = {str(n), f"{n:,}", f"{n:,}".replace(",", " ")}
  if n < len(WORDS):
    tokens.add(WORDS[n])
  if n == 1 and singular:
    tokens.update(["a", "an"])
  return (
    r"(?<![\w.,])(?<!\b\d )(?<!\b\d\d )(?<!\b\d\d\d )(?:"
    + "|".join(re.escape(s) for s in sorted(tokens, key=len, reverse=True))
    + r")(?![\d.]|\s?%)"
  )


def stated_nodes(s, n):
  # A server family string is allowed between the count and the unit, but never another quantity.
  return bool(
    re.search(
      number(n) + r"(?:-|\s+)(?:(?!cores?|racks?|chassis|GPUs?|and\b|or\b|CPU\b)"
      r"\(?[a-z][\w().+-]*\s+){0,5}(?:nodes?|nodos?|servers?|DGX [\w-]+ systems?)\b"
      r"(?!\s+(?:per|in each|/)\s*(?:chassis|rack|cabinet))",
      s,
      re.I,
    )
    or re.search(r"\b(?:compute |GPU )?nodes?(?:\s+count)?\s*[:|]\s*" + number(n) + r"\b", s, re.I)
  )


def table_values(s):
  if s.count(" // ") != 1:
    return None
  head, body = ([p.strip() for p in section.split("|")] for section in s.split(" // "))
  if len(head) != len(body) or not re.fullmatch(r"GPUs?|APUs?|accelerators?", body[0], re.I):
    return None
  values = []
  for expr in (r"per (?:compute )?node", r"aggregate|total|system total"):
    found = [v for h, v in zip(head, body, strict=True) if re.fullmatch(expr, h, re.I)]
    if len(found) != 1 or not re.fullmatch(SIZE, found[0]):
      return None
    values.append(int(re.sub("[, ]", "", found[0])))
  return tuple(values)


def stated_per(s, n):
  numeric = number(n, True)
  return bool(
    re.search(numeric + r"(?:\s*[x×]\s*|\s+|-)" + DEVICE, s, re.I)
    or re.search(r"\b(?:GPU|APU|accelerator)s?\b[^|]{0,8}\|[^|:;]{1,90}\s+[x×]\s*" + number(n) + r"\s*$", s, re.I)
    or re.search(r"\b(?:GPUs?|accelerators?)(?:\s+per\s+|\s*/\s*)node\s*[:|]\s*" + number(n) + r"\b", s, re.I)
  )


def explicit_totals(s):
  return {
    int(re.sub("[, ]", "", v))
    for v in re.findall(rf"\b(?:total(?: of)?|compris(?:es|ing)|includes|system has)\s+({SIZE})\s+{DEVICE}", s, re.I)
  }


def valid_link(rows, a, b, n):
  # When two sections differ, a second mention of the very same node count is required.
  first, second = rows[a - 1], rows[b - 1]
  if a == b or stated_nodes(second["text"], n):
    return True
  if first["section"] != second["section"] or abs(a - b) > 7:
    return False
  for row in rows[min(a, b) : max(a, b) - 1]:
    if re.search(
      rf"(?<![\w.,]){SIZE}[- ](?:(?:GPU|compute|accelerated|standard) ){{0,2}}(?:nodes|servers|nodos)\b",
      row["text"],
      re.I,
    ):
      return False
  return bool(first["heading"])


def candidate(group, rows):
  if not group["nodes"]:
    return "absent_node_count", None
  points = [v[0] for v in group.values() if v]
  if not all(1 <= k <= len(rows) for k in points):
    return "out_of_source", None
  if any(
    PROHIBITED.search(rows[i - 1]["text"])
    or PROHIBITED.search(rows[i - 1]["heading"])
    or roles.INEXACT.search(rows[i - 1]["text"])
    or roles.RESTRICTED.search(rows[i - 1]["text"])
    for i in points
  ):
    return "invalid_count_scope", None
  ni, n = group["nodes"]
  line = rows[ni - 1]["text"]
  if (
    not 2 <= n <= 100000
    or not stated_nodes(line, n)
    or re.search(
      r"\b(?:racks?|cabinets?|chassis)\b[^.]{0,12}\b(?:each with|each containing)\s+" + number(n), line, re.I
    )
  ):
    return "unsupported_node_claim", None
  total = None
  if group["total"]:
    ti, total = group["total"]
    s = rows[ti - 1]["text"]
    table = table_values(s)
    if total not in explicit_totals(s) and (not table or total != table[1]):
      return "unsupported_total_claim", None
  if not group["per"]:
    if not total or ni != ti or n > total or total % n or total // n > 32:
      return "unproved_per_node", None
    qty = total // n
    grade = "uniformity_assumption"
  else:
    pi, qty = group["per"]
    spec = rows[pi - 1]["text"]
    table = table_values(spec)
    if not 1 <= qty <= 32 or not (stated_per(spec, qty) or table and table[0] == qty):
      return "unsupported_per_node_claim", None
    explicit = explicit_totals(line) | explicit_totals(spec)
    if total is not None and total != n * qty or explicit - {n * qty}:
      return "inconsistent_package_totals", None
    if (
      table
      and table[0] == qty
      and total
      and pi == ti
      and table[1] == total
      and (stated_per(line, qty) and ALLOCATION.search(line) or valid_link(rows, ni, pi, n))
    ):
      grade = "checked_inventory"
    elif total and ni == pi == ti and ALLOCATION.search(spec):
      grade = "checked_inventory"
    elif not valid_link(rows, ni, pi, n):
      return "unproved_partition_join", None
    elif total and ti not in (ni, pi):
      return "unproved_total_scope", None
    elif ALLOCATION.search(spec):
      grade = "direct_pair"
    elif re.search(r"\b\d+\s*[×x]|[×x]\s*\d+\b", spec):
      grade = "section_pair"
    else:
      return "no_per_node_context", None
  return grade, dict(nodes=n, packages=qty, total=total, positions=sorted(set(points)))


def check_response(path, seal, reply):
  rows = locate.index(path)
  packet = dict(document=seal, rows=locate.excerpts(rows), index=digest(encode(rows)))
  if (
    reply.get("format") != "texsys.locator.output/1"
    or reply["document"] != seal
    or reply["index"] != packet["index"]
    or reply.get("model") != predict.MODEL
    or reply["runner"] != file_sha(Path(predict.__file__))
    or reply["request"] != digest(encode(predict.request(packet, predict.MODEL)))
  ):
    raise ValueError("proposal_or_document_drift")
  groups = predict.parse(encode(dict(groups=reply["groups"])).decode())
  if reply["status"] != "ok" or reply.get("engine") != predict.MODEL or reply.get("finish") != "stop":
    return rows, []
  return rows, groups


def resolve(path, seal, reply, e, base):
  rows, groups = check_response(path, seal, reply)
  history = []
  proposals = []
  seen = set()
  for group in groups:
    grade, obj = candidate(group, rows)
    history.append(dict(input=group, result=grade))
    if not obj:
      continue
    identity = (obj["nodes"], obj["packages"], rows[group["nodes"][0] - 1]["section"])
    if identity in seen:
      continue
    seen.add(identity)
    proposals.append((grade, obj))
  grade = "base" if base else "unresolved"
  result = base
  if not base and proposals:
    blocked = any(
      flag.startswith(("conflict_", "ambiguous_", "mixed_", "unresolved_", "partition_", "site_package_"))
      for flag in e.flags
    )
    strong = [x for x in proposals if x[0] == "checked_inventory" and not blocked]
    chosen = strong or proposals
    scopes = []
    for proof, obj in chosen:
      pointers = [rows[i - 1] for i in obj["positions"]]
      locs = " + ".join(line["location"] for line in pointers)
      scoped = homogeneous_partition(
        obj["nodes"], obj["packages"], proof + " · " + locs, locs, e, encode(pointers).decode(), obj["total"]
      )
      if scoped:
        scopes.append(scoped)
    if scopes:
      result = {"compute_pool": scopes}
      grade = "crosscheck" if strong else "conditional"
      if not strong:
        e.reject("conditional_inventory_only")
  return result, dict(
    grade=grade, status=reply["status"], attempts=history, index=reply["index"], proposal=digest(encode(reply))
  )
