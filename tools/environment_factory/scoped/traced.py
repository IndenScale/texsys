"""Admit a scoped observation only under a pinned source manifest and the reader that produced it."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "time_series"), str(HERE.parent / "finite")]
import series_paths as lib  # noqa:E402
import contract_cases as support  # noqa:E402
from texsys.strict_json import loads  # noqa:E402
from series_paths import check, fingerprint, file_sha, require  # noqa:E402

VERSION = "texsys.physical.slice/1"


def material(family, source, scope, facts, method, witness):
  check(
    all(type(k) is str and k for k in [family, source, scope, method]) and type(witness) is dict and witness,
    "Missing lineage",
  )
  return lib.encode(
    dict(
      version=VERSION,
      family=family,
      source=source,
      scope=scope,
      facts=facts,
      extractor=method,
      trace=fingerprint(witness),
    )
  )


def approvals(items):
  # This set is held outside writable task inputs. One reader may issue several components per original.
  return frozenset(lib.digest(v) for v in items.values())


def stage(items, root):
  check(items and len(approvals(items)) == len(items), "Uncollapsed duplicate or empty study")
  root.mkdir(parents=True, exist_ok=True)
  expected = {}
  for key, blob in sorted(items.items()):
    mid = fingerprint(key)[7:39]
    check(mid not in expected, "Aliased scope")
    path = root / mid
    if not path.exists():
      with path.open("xb") as f:
        f.write(blob)
    check(not path.is_symlink() and path.read_bytes() == blob, "Source changed")
    expected[mid] = key
  check({p.name for p in root.iterdir()} == expected.keys(), "Foreign scope")
  return expected


class Driver(support.Evaluated):
  def __init__(self, study, accepted):
    super().__init__(study.SCOPE, study.__file__, study, study.kernel, study.proof)
    self.accepted = frozenset(accepted)

  def dependencies(self):
    modules = [
      Path(m.__file__)
      for m in (lib, support, sys.modules[__name__], self.kernel, self.proof, self.rules, lib.qualified, lib.delivery)
    ]
    modules.extend(lib.HOME / p for p in ("uv.lock", "pyproject.toml"))
    modules.extend(self.rules.sources())
    return dict(
      programs={str(p.resolve().relative_to(lib.ROOT)): file_sha(p) for p in modules},
      core=lib.qualified.implementation(),
    )

  def recipe(self, obs):
    return self.rules.recipe(obs)

  def observe(self, raw):
    seal = lib.digest(raw)
    require(seal in self.accepted, "unknown_observation")
    r = loads(raw.decode())
    require(
      r.keys() == {"version", "family", "source", "scope", "facts", "extractor", "trace"}
      and r["version"] == VERSION
      and r["family"] == self.SCOPE["family"],
      "unbound_observation",
    )
    return r["facts"], dict(
      source=seal,
      facts=fingerprint(r["facts"]),
      origin=r["source"],
      scope=r["scope"],
      method=r["extractor"],
      witness=r["trace"],
    )

  def prompt(self, record):
    return self.rules.prompt(record)

  def trusted(self, out, pin):
    root = lib.batches.trusted(self, out, pin)
    self.check_sources(lib.load(root / "inputs.json"))
    return root

  def check_sources(self, index):
    active = {it["seal"] for it in index["entries"].values()}
    check(active <= self.accepted and len(active) == index["materials"], "Release includes unverified source material")

  def build(self, src, out, engine, prior=None):
    self.check_sources(lib.batches.discover(src)[1])
    if prior:
      self.trusted(*prior)
    result = lib.batches.build(self, src, out, engine, prior)
    self.trusted(out, result["content"])
    return result


def policy(driver):
  return fingerprint(lib.batches.freeze(driver))


def controls(vector, second, more, initial):
  v = vector["plan"]
  return dict(
    reference=vector,
    conservation=second,
    alternative=more,
    initial=dict(plan=initial),
    absent=None,
    missing={},
    invalid=[],
    short=dict(plan=v[:-1]),
    boolean=dict(plan=[bool(v[0]), *v[1:]]),
    fraction=dict(plan=[float(v[0]), *v[1:]]),
    oversized=dict(plan=[2**64, *v[1:]]),
    claim=dict(plan=v, pass_all=True),
    compound=dict(plan=initial, score=1),
    duplicate=dict(plan=[v, v]),
  )
