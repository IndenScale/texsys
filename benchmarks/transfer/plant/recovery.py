"""Leave each scoped document out once. Recover all its branch duties from the signed cold read."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reserve_trials as tests  # noqa:E402
from plant_inputs import check, file_sha, seal, read, sensor  # noqa:E402
import reintroduction as compare  # noqa:E402

POLICY = "sha256:6dac19e77995df92de789b18f4d30fb306906658dea620088e89fbba665e1741"
REGISTER = {
  "dev": "sha256:9a97fee7e6a50470d7b8dfc24cbe1478cb688b2cdeca44ade9f4701466489a90",
  "first": "sha256:06ed5f2e92b7293946f7d5d37a32bcf84d0465f02e92abb3f783e0c6770556d8",
  "second": "sha256:eb4d179563666f77953d76e47702864d1d4c202becd5e5016b65396a0e6ebf5d",
}


def main(w):
  root = w / "resilient"
  tests.frozen(root, POLICY)
  time = {}
  doc = {}
  for part, pin in REGISTER.items():
    step = read(root / (part + ".json"))
    group, stamp = tests.sources(w, part, root, pin, POLICY)
    group.restored(stamp)
    paths = [w / name / (part + ".json") for name in ("duties", "replica")]
    check(all(file_sha(p) == step["observed"] for p in paths), "Replica read disagreement")
    clocks = [read(p.with_name(part + "-clock.json")) for p in paths]
    meta, prior = sensor.inputs(w, part)
    check(
      all(c["receipt"] == step["observed"] and c["elapsed_ms"].keys() == meta.keys() for c in clocks), "Missing timings"
    )
    time[part] = [file_sha(p.with_name(part + "-clock.json")) for p in paths]
    for k, m in meta.items():
      headings = step["coverage"]["sources"][k]["scopes"]
      r = dict(
        phase=part,
        source=m["digest"],
        series=m["publication"],
        scopes=len(headings),
        prior=bool(prior["records"][k]["tasks"]),
        read_ms=[c["elapsed_ms"][k] for c in clocks],
      )
      if headings:
        pair = compare.measure(group, stamp, headings)
        r["experiment"] = pair
        print(
          part, k, len(headings), pair["new_classes"], pair["reused"]["seconds"], pair["fresh"]["seconds"], flush=True
        )
      doc[k] = r
  result = dict(
    format="texsys.plant.restoration/1",
    program=file_sha(Path(__file__)),
    helper=file_sha(Path(compare.__file__)),
    controls=REGISTER,
    method=POLICY,
    clocks=time,
    documents=doc,
  )
  print(seal(root / "restoration.json", result))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  main(p.parse_args().home.resolve())
