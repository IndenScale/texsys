"""Loss-bounded projection of a static, published review notice. No JavaScript, CSS or external requests."""

from __future__ import annotations
from hashlib import sha256
import re
import unicodedata

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

BLOCK = frozenset(
  "address article aside blockquote body br caption dd details dialog div dl dt fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section summary table td th tr ul".split()
)
SKIP = frozenset("script style template iframe noscript object embed svg canvas".split())
DANGER = re.compile(
  r"(?:审查意见|机柜|功率|用能设备|装机|设备总|千瓦|兆瓦|千伏安|千瓦时|热回收|余热|撤回|撤销|废止|修订|注销|失效|更正|作废|无效|取消|有误|不实|停用|不予|否认|不适用|不正确|不纳入|UPS|[0-9０-９]\s*(?:[kMG]W|k?VA|台|套|面|组|个(?:柜|机柜|模块|箱|回路)|%))",
  re.I,
)
CONTROL = re.compile(
  r"(?i)(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)|opacity\s*:\s*0(?:\.0*)?(?:[ ;!]|$)|font-size\s*:\s*0(?:px|em|pt|%)?(?:[ ;!]|$)|text-indent\s*:\s*-)"
)
HIDE = re.compile(r"(?i)(?:^|[ _-])(?:hidden|invisible|deleted|obsolete|sr-only)(?:$|[ _-])")
MAXIMUM = 2_000_000


class Ambiguous(ValueError):
  """No qualified static textual source."""


def need(ok, reason):
  if not ok:
    raise Ambiguous(reason)


def seal(data):
  return "sha256:" + sha256(data).hexdigest()


def collapse(s):
  return re.sub("[ \t\r\n\u00a0\u3000]+", " ", s).strip()


def hidden(node):
  return (
    node.name in {"s", "del", "strike"}
    or node.has_attr("hidden")
    or str(node.get("aria-hidden")).lower() == "true"
    or CONTROL.search(node.get("style", ""))
    or HIDE.search(" ".join(node.get("class", [])))
  )


def project(text, engine):
  soup = BeautifulSoup(text, engine)
  need(len(soup.find_all("body")) == 1 and len(soup.find_all("title")) == 1, "page_structure")
  titles = soup.find_all("meta", attrs={"name": re.compile("^articleTitle$", re.I)})
  need(len(titles) == 1, "one_article_identity")
  title = collapse(titles[0].get("content", ""))
  need(
    6 <= len(title) <= 512 and "节能" in title and "审查意见" in title and title in collapse(soup.title.get_text()),
    "article_identity",
  )
  need(len(soup.find_all(True)) <= 20000, "page_nodes")
  lines = []
  pieces = []

  def end_block():
    value = collapse("".join(pieces))
    if value:
      lines.append(value)
    pieces.clear()

  def walk(node, depth=0):
    need(depth < 96, "page_depth")
    if isinstance(node, Comment):
      need(not DANGER.search(str(node)), "unprinted_claim")
      return
    if isinstance(node, NavigableString):
      pieces.append(str(node))
      return
    if not isinstance(node, Tag):
      return
    if node.name in SKIP or hidden(node):
      # Hidden navigation is common. Never hide a competing claim, a negation
      # or a digit inside a paragraph, even if the remainder is interpretable.
      content = collapse(" ".join(str(x) for x in node.descendants if isinstance(x, NavigableString)))
      need(
        not content
        or (
          not DANGER.search(re.sub(r"\d+%", "", content) if node.name in {"script", "style"} else content)
          and not node.find_parent(["p", "td", "h1", "h2", "h3"])
          and (node.name in {"script", "style"} or title not in lines)
        ),
        "unprinted_claim",
      )
      if content:
        end_block()
      return
    need(
      not any(DANGER.search(str(node.get(attr, ""))) for attr in ["alt", "aria-label", "title", "data-value"]),
      "competing_caption",
    )
    need(node.name not in ("math", "sub", "sup") or not re.search(r"\d", node.get_text()), "ambiguous_exponent")
    if node.name in BLOCK:
      end_block()
    for child in node.children:
      walk(child, depth + 1)
    if node.name in BLOCK:
      end_block()

  walk(soup.body)
  end_block()
  need(lines.count(title) == 1, "body_identity")
  pos = lines.index(title)
  need(not any(DANGER.search(line) for line in lines[:pos]), "claim_before_heading")
  need(len(lines) > pos + 1 and len(lines) <= 20000, "empty_article")
  return title, lines


def render(data):
  need(32 <= len(data) <= MAXIMUM, "page_budget")
  try:
    text = data.decode("utf-8-sig")
  except UnicodeError as exc:
    raise Ambiguous("page_encoding") from exc
  need(not any(unicodedata.category(x) in ("Cc", "Cf") and x not in "\t\n\r" for x in text), "invisible_control")
  try:
    one = project(text, "lxml")
    two = project(text, "html.parser")
  except (RecursionError, AssertionError, UnicodeError) as e:
    raise Ambiguous("malformed_dom") from e
  need(one == two, "dom_projection_disagreement")
  title, lines = one
  out = ("\n".join(lines) + "\n").encode()
  return out, dict(
    method="static-two-dom/1",
    source=seal(data),
    title=seal(title.encode()),
    article_line=lines.index(title) + 1,
    lines=len(lines),
    output=seal(out),
  )
