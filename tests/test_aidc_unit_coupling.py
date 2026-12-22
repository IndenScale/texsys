"""DC06 同一双柜对象上的联算、离散时钟、独立裁决与证据重放。"""

from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import sys

import numpy as np
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))


@pytest.fixture(scope="module")
def base():
  from unit_coupling import basis
  from unit_design.study import evaluate
  from mdr.register import read
  raw=basis.design
  u=basis.DEFAULT
  parent=read(raw.row.DEFAULT/"src/derived-design.json")
  cfg=read(u/"src/design.json")
  catalog=read(u/"src/catalog.json")
  data=evaluate(parent,cfg,catalog,raw.comparison(u,cfg,catalog))
  data.update(fluid=parent["hydraulic_network"]["fluid"],site=parent["site_conditions"])
  return basis.bind(basis.controller(u),data,u)


@pytest.fixture
def ctx(base):
  return {k:(v if k=="fsm" else deepcopy(v)) for k,v in base.items()}


def scenario(ctx,name):
  return next(s for s in ctx["e10"]["scenarios"] if s["id"]==name)


def sample(d,t):
  return d["trace"][t-d["trace"][0]["t"]]


def study(ctx,name,edit=None):
  from unit_coupling.audit import assess
  from unit_coupling.simulation import simulate
  s=scenario(ctx,name)
  a=simulate(ctx,s)
  b=simulate(ctx,s,step=.5)
  c=simulate(ctx,s,mesh=2)
  if edit:
    edit(a)
  return a,assess(ctx,s,a,b,c)


@pytest.mark.parametrize("active",["XDU-01","XDU-02"])
def test_heat_capacity_and_isolation_analytic(ctx,active):
  from unit_coupling.network import Loop
  loop=Loop(ctx,active,1)
  assert len(loop.initial)==58
  primary=ctx["data"]["trials"]["catalog"]["heat"]["A"]
  assert primary["cdu_duty_kw"]==pytest.approx(359.3)
  x=loop.initial
  op=loop.get_op(None)
  assert len(loop.values(x,op))==30 and len(op["pt"])==10
  y,err=loop.advance(x,1.,True,True,-primary["cdu_duty_kw"],None)
  assert abs(err)<1e-8 and np.max(np.abs(y-x))<1e-10
  lane="SU1-RK02/L1"
  other="SU1-RK02/L2"
  blocked=loop.get_op(lane)
  assert blocked["residual_kpa"]<1e-8
  assert blocked["lpm"][lane]==0 and 109<blocked["lpm"][other]<110
  assert blocked["total_lpm"]==pytest.approx(sum(blocked["lpm"].values()))
  assert blocked["total_lpm"]<op["total_lpm"]
  assert "supply/SU1-RK02/L1/drop/PT" not in blocked["pt"]
  for _ in range(20):
    y,residual=loop.advance(y,.25,True,True,-359.3,lane)
    assert abs(residual)<1e-8
  # Isolated lane, no heat transport. T(t)=T0+Q*t/(m cp).
  reference=45+86.4*5/(16*1.015*3.92)
  assert y[loop.rack[lane]]==pytest.approx(reference,abs=1e-9)
  assert y[loop.rack[other]]<45


@pytest.mark.parametrize("name,rail,cdu",[("transfer","A","XDU-01"),("maintenance","B","XDU-02"),
    ("cross-a","A","XDU-02"),("cross-b","B","XDU-01")])
def test_timing_bridge_and_conservation(ctx,name,rail,cdu):
  r,z=study(ctx,name)
  assert z["status"]=="pass" and z["affected_it_kw"]==0
  assert r["active"]==cdu and r["rail"]==rail
  assert z["recovery_confirmed_s"]==257 and z["meter_confirmed_s"]==257
  assert [(t["at_s"],t["to"]) for t in r["transitions"]]==[(0,"BRIDGE"),(15,"WAIT"),(195,"RAMP"),(227,"RUN")]
  assert sample(r,0)["commands"]["store"] and sample(r,0)["valve_fraction"]==0
  assert sample(r,7)["valve_fraction"]<1 and sample(r,8)["valve_fraction"]==1
  assert not sample(r,14)["inputs"]["source"] and sample(r,15)["inputs"]["source"]
  assert sample(r,194)["interval_kj"]["plant"]==0
  assert sample(r,195)["available_plant_kw"]==0 and sample(r,195)["interval_kj"]["plant"]>0
  assert sample(r,225)["available_plant_kw"]==pytest.approx(450.)
  q=r["balance"]
  assert q["ups_kj"]==pytest.approx(ctx["data"]["trials"]["catalog"]["power"][rail]["input_kw"]*15)
  assert q["water_delta_kj"]==pytest.approx(q["liquid_kj"]-q["plant_kj"]-q["discharged_kj"],abs=1e-5)
  assert abs(q["integrated_residual_kj"])<1e-5 and abs(q["electrical_balance_kj"])<1e-6
  assert q["discharged_kj"]/3600==pytest.approx(23.34,abs=.01)
  assert z["max_mesh_difference_k"]<.009 and z["max_step_difference_k"]<.001
  assert 33<z["peak_c"]<34
  for tag,path in z["transport"]["paths"].items():
    assert tag.startswith("supply/SU1-") and 25<path["travel_s"]<34
  assert len(z["transport"]["paths"])==4


def test_unbiased_and_hidden_high_temperature_are_same_plant(ctx):
  from unit_coupling.simulation import point
  good,a=study(ctx,"late")
  drift,b=study(ctx,"hidden")
  sensor=point("XDU-01")
  assert a["first_temperature"]==b["first_temperature"]
  assert a["first_temperature"]["at_s"]==336
  assert a["first_temperature"]["point"]==sensor
  assert a["gates"]["power"]=="pass" and a["gates"]["temperature"]=="fail"
  assert b["affected_it_kw"]==360 and b["unserved_it_kwh"]==0
  assert a["peak_c"]==pytest.approx(39.0814,abs=.001)
  assert a["recovery_confirmed_s"]==1254 and b["meter_confirmed_s"] is None
  assert b["points"][sensor]["peak_c"]-b["points"][sensor]["peak_reading_c"]==pytest.approx(4)
  assert b["points"][sensor]["hidden"][0]=={"first_s":336,"last_s":480,"count":145,"sample_span_s":144,"right_censored":True}
  assert not a["points"][sensor]["hidden"] and not b["points"][sensor]["observed"]
  assert all(i["physical"]==j["physical"] for i,j in zip(good["trace"],drift["trace"],strict=True))
  assert sensor in sample(good,350)["alarms"] and sensor not in sample(drift,350)["alarms"]
  for tag,ref in b["transport"]["paths"].items():
    assert ref["max_difference_k"]<.08
    assert abs(ref["first_above_s"]-b["points"][tag]["physical"][0]["first_s"])<=2
  assert min(v["physical"][0]["first_s"] for k,v in b["points"].items() if k!=sensor)==363
  assert drift["events"]["storage_empty_s"]==223.5


def test_deadline_is_independent_of_whether_temperature_is_high(ctx):
  r,a=study(ctx,"delayed")
  assert r["events"]["plant_permit_s"]==270 and r["events"]["qualified_s"]==15
  assert a["gates"]["power"]==a["gates"]["temperature"]=="pass"
  assert a["status"]==a["gates"]["recovery"]=="fail"
  assert a["recovery_confirmed_s"]==773 and a["first_issue"]["at_s"]==480
  assert a["peak_c"]<38


@pytest.mark.parametrize("name,status,gate",[("stale","indeterminate","observation"),("stale-ready","indeterminate","observation"),
  ("common","fail","flow"),("ups","fail","power"),("locked","fail","sequence"),("valve","fail","sequence"),
  ("lane","fail","flow"),("retrip","fail","temperature"),("sag","pass","temperature"),
  ("proof","fail","temperature"),("near","indeterminate","observation"),("warm-start","pass","power")])
def test_interlocks_and_physical_feedback(ctx,name,status,gate):
  r,a=study(ctx,name)
  assert a["gates"][gate]==status
  if name=="common":
    assert sample(r,0)["state"]=="BLOCK" and sample(r,0)["commands"]["pump"] and not sample(r,0)["pump_running"]
    assert a["affected_it_kw"]==360 and r["truncated"]["reason"]=="temperature-outside-model"
  if name=="ups":
    off=0.9*3600/ctx["data"]["trials"]["catalog"]["power"]["A"]["input_kw"]
    assert r["events"]["ups_empty_s"]==pytest.approx(off)
    assert a["unserved_it_kwh"]==pytest.approx((15-off)*.1)
  if name=="locked":
    assert r["events"]["open_proof_s"]==8 and r["balance"]["discharged_kj"]==0
    assert a["first_issue"]["reason"]=="no-discharge"
  if name=="lane":
    assert a["affected_racks"]==["SU1-RK02"] and a["affected_it_kw"]==180 and a["gates"]["temperature"]=="pass"
    assert a["low_flow"]["supply/SU1-RK02/L1/drop/FT"][0]["count"]==5
    assert a["transport"]["status"]=="not-applicable"
  if name=="proof":
    assert sample(r,36)["state"]=="BLOCK" and sample(r,36)["pump_running"]
    assert sample(r,36)["bad_quality"]["supply/XDU-01/drop/FT"]=="stale"
  if name=="warm-start":
    assert sample(r,0)["state"]=="OFF" and sample(r,0)["it_kw"]==0
    assert sample(r,10)["state"]=="PRIME" and sample(r,15)["it_kw"]==360
    assert r["balance"]["it_unserved_kj"]==0
  if name=="near":
    assert a["gates"]["temperature"]=="pass" and a["status"]=="fail"
  if name=="stale-ready":
    assert sample(r,240)["state"]=="BLOCK" and a["status"]=="indeterminate"
  if name=="stale":
    assert a["status"]=="indeterminate" and a["gates"]["temperature"]=="pass"


def test_scope_loss_and_nonfinite_signals(ctx):
  from unit_coupling import basis
  from unit_coupling.simulation import simulate
  from unit_coupling.network import Loop
  def edit(d):sample(d,17)["physical"].pop("supply/SU1-RK02/L1/drop/FT")
  _,verdict=study(ctx,"transfer",edit)
  assert verdict["gates"]["flow"]=="indeterminate"
  _,unknown=study(ctx,"transfer",lambda r:sample(r,23)["physical"].update({"supply/XDU-01/drop/TT":math.nan}))
  assert unknown["status"]=="indeterminate" and unknown["transport"]["status"]=="indeterminate"
  with pytest.raises(ValueError,match="不连续"):
    study(ctx,"transfer",lambda r:r["trace"].pop(20))
  with pytest.raises(ValueError,match="删减"):
    study(ctx,"transfer",lambda r:sample(r,20).update(demand_kw=0))
  with pytest.raises(ValueError,match="网格"):
    simulate(ctx,scenario(ctx,"transfer"),step=.3)
  with pytest.raises(ValueError):
    Loop(ctx,"XDU-01",1).get_op("UNKNOWN")
  with pytest.raises(ValueError):
    ctx["model"]["primary"]["mixed_water_kg"]=math.nan
    Loop(ctx,"XDU-01",1)
  ctx["data"]["assembly"]["points"].pop("supply/XDU-02/drop/FT")
  with pytest.raises(ValueError,match="测点覆盖"):
    basis.bind(ctx,ctx["data"],basis.DEFAULT)


@pytest.mark.parametrize("name,mutate",[("mdr/commissioning.json",lambda s:s.replace('"maximum_supply_c": 38','"maximum_supply_c": 50')),
 ("mdr/commissioning-items.json",lambda s:s+' '),("mdr/commissioning.json",lambda s:s.replace("SU1-RK02","SU1-RK03"))])
def test_project_cannot_weaken_criteria(tmp_path,name,mutate):
  from unit_coupling import basis
  path=tmp_path.resolve()/"examples"/"project"
  shutil.copytree(basis.DEFAULT,path)
  from texsys.locked_assets import locked_package_roots
  for key,source in locked_package_roots(basis.DEFAULT).items():
    shutil.copytree(source,tmp_path/"packages"/key,ignore=shutil.ignore_patterns("__pycache__",".texsys","build"))
  assert basis.snapshot(path)==basis.snapshot(basis.DEFAULT)
  file=path/name
  file.write_text(mutate(file.read_text()))
  with pytest.raises(ValueError,match="独立判据"):
    basis.snapshot(path)


@pytest.mark.parametrize("field",["clear_c","restart_s","stroke_s","nonfinite"])
def test_reject_invalid_control_inputs(tmp_path,field):
  from unit_coupling import basis
  path=tmp_path.resolve()/"project"
  shutil.copytree(basis.DEFAULT,path)
  model=json.loads((path/basis.MODEL).read_text())
  if field=="clear_c":
    model["control"][field]=40
  if field=="restart_s":
    model["backup"][field]=1.5
  if field=="stroke_s":
    model["store"][field]=0
  if field=="nonfinite":
    model["store"]["kw"]=float("inf")
  (path/basis.MODEL).write_text(json.dumps(model))
  with pytest.raises(ValueError):
    basis.controller(path)
