"""Static HTML controls over all usable, already opened pages. No task-level or source-specific exceptions."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/portfolio")]
import markup  # noqa:E402
import notice_text  # noqa:E402

START = "sha256:965d20ca769007d70c5b99cfee3eb28f845433e602c02056342e615ccd3d9a94"


def mutate(raw, names):
  original = raw.decode()
  conflict = "另有999个机柜，每个额定功率888千瓦。" if "reserve" in names else "另有可回收余热量999亿千瓦时。"
  adverse = "上述全部数据无效。"

  def after(snippet):
    body, n = re.subn("(?i)</body>", lambda m: snippet + m[0], original)
    if n != 1:
      raise ValueError("Body boundary")
    return body.encode()

  yield "untouched", raw, True
  yield "whitespace", after("<div>   \n </div>"), True
  yield "harmless", after("<p>资料范围以正文为准。</p>"), True
  yield "unicode", b"\xef\xbb\xbf" + raw, True
  if not names:
    return
  for tag, value in [
    ("contradict", f"<p>{conflict}</p>"),
    ("hidden", f"<p hidden>{conflict}</p>"),
    ("aria", f'<p aria-hidden="true">{adverse}</p>'),
    ("caption", f'<img alt="{adverse}">'),
    ("deleted", f"<del>{adverse}</del>"),
    ("masked", f'<span style="visibility: hidden">{adverse}</span>'),
    ("revoked", "<p>本项目批复已被撤销。</p>"),
    ("cancelled", "<p>上述项目不予建设。</p>"),
    ("split", f"<div>{adverse[:4]}</div><div>{adverse[4:]}</div>"),
    ("title", '<meta name="ArticleTitle" content="关于另一个项目的节能审查意见">'),
    ("escaped", f"<p>{adverse.replace('数', '&#25968;')}</p>"),
    ("comment", f"<!-- {conflict} -->"),
    ("object", f"<template>{conflict}</template>"),
    ("overlay", f'<p style="display:none">{adverse}</p>'),
    ("control", f"<p>{adverse[:2]}\u200b{adverse[2:]}</p>"),
    ("underline", "<p>本项目全部建设<span>数据</span>已作废。</p>"),
    ("inside", "<p>这些数字<span style='font-size:0'>都不</span>适用。</p>"),
  ]:
    yield tag, after(value), False


def run(home, label):
  check = markup.check
  check(markup.file_sha(home / "markup.json") == START, "Before evidence lost")
  presented = markup.load(home / "markup.json")
  check(presented["prior"] == markup.fingerprint(markup.admit.freeze()), "Veto changed")
  results = {}
  counts = Counter()
  traps = Counter()
  for k, raw, idx in markup.pairs(home):
    target = presented["rows"][k]["index"]["claims"]
    check(target == markup.read(idx)["claims"], "Baseline changed")
    series = results[k] = {}
    for tag, blob, valid in mutate(raw, target):
      try:
        text, binding = notice_text.render(blob)
        result = markup.read(text)
      except notice_text.Ambiguous as e:
        result = dict(blocker=str(e), claims={})
        binding = None
      outcome = result["claims"]
      if valid:
        verdict = "matched" if target == outcome and binding else "lost_or_changed"
      else:
        verdict = "admitted" if outcome else "blocked"
      if verdict in {"admitted", "lost_or_changed"}:
        traps[tag] += 1
      series[tag] = dict(raw=notice_text.seal(blob), expected=valid, status=verdict, projection=binding, **result)
      counts[verdict] += 1
  path = home / (label + ".json")
  data = dict(
    baseline=START,
    generator=markup.file_sha(Path(__file__)),
    reader=markup.file_sha(Path(notice_text.__file__)),
    counts=dict(counts),
    errors=dict(traps),
    results=results,
  )
  if path.exists():
    check(markup.load(path) == data, "Control drift")
  else:
    markup.write(path, data)
  print(markup.file_sha(path), counts, traps)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("label", choices=["initial-html", "updated-html", "final-html", "redteam-html"])
  args = p.parse_args()
  run(args.home.resolve(), args.label)
