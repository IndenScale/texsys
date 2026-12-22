"""Shared engineering assignments. The observation, identity and admissibility come from the compiler."""

DESIGNS = {
  "diagnose": """Plan a commissioning test for the specified single-endpoint outage model.
The study lists ordered endpoint names and an ordered list of probes. Each probe is a pair of
zero-based indices into the endpoint list. A selected probe reports a loss if either endpoint is out.
In the healthy state no probe reports a loss. The observation is the set of failed selected probe IDs.
Return plan as a list of distinct zero-based indices into study.probes. Every healthy or single-failure
state must give a different observation. Covering all endpoints alone does not ensure isolation.
Minimize the number of selected probes. Assume ideal sensors and the stated condition.
The arrangement in study is the qualified baseline for this exercise, without any field changes.""",
  "fixture": """Plan a parallel commissioning cycle for the declared firmware layout. The ordered list
observed.sites contains one logical [row,column] per contact. The tester can address a logical row
and a logical column at most once each in any frame. Return one integer frame ID per contact, in
exactly the given order, in plan. Frames range from zero through study.frame_limit minus one.
Cover every contact once. Minimize the number of distinct frames used after satisfying all constraints.
This is a logical test-rig schedule. It does not assume that firmware rows correspond to physical pins.""",
  "fabric": """Design independent two-level compute pods for the specified physical accelerator population.
The study requires one equal-rate link per physical package. Partition ALL nodes exactly once.
Return plan as a list of at most study.max_pod_types entries. An entry is four positive integers
[copies, nodes_per_pod, leaves_per_pod, spines_per_pod]. Each switch has study.ports ports.
Every pod is self-contained. Connect each leaf to each spine once. Stripe node links cyclically
across leaves, starting at leaf zero and continuing across node boundaries. Each node's links must
terminate on distinct leaves. No leaf may be empty. Keep every leaf's downlinks at full rate after
any one spine is lost, even on the most heavily loaded leaf. Include access and uplink ports in
normal port budgets. Minimize total switches times study.unit_switch plus all access and
leaf-to-spine cables times study.unit_cable. No inter-pod bandwidth commitment is made.""",
  "transfer": """Lay out two independent whole-rack feeds per rack. Expand observed.distribution in
the listed order, repeating each rack type by count. Return plan as a list of [primary,backup]
integer train IDs for every rack in this order. There are observed.active plus observed.reserve
trains numbered from zero. They are interchangeable. The IDs of each pair must differ.
In normal operation all rack kW go to the primary. When any ONE train fails, only its racks move,
each entirely to its assigned backup. No surviving train may exceed observed.ups_kw in any state.
Minimize the worst train kW over normal operation and every single outage. This is a study of
steady active-power allocation under the stated transfer assumption.""",
  "thermal": """Select redundant liquid and air module banks to remove the specified IT heat load.
Study conditions assume all IT kW become sensible heat in the stated proportions. Return plan as
two arrays, liquid first and air second. Each has three nonnegative integer counts in the order of
study.liquid_kw or study.air_kw. Each bank must meet its share separately with any one of its modules
removed. Each has study.max_units_per_bank positions. Minimize total equipment cost index using
study.liquid_cost and study.air_cost. The water duty uses the given specific heat and temperature rise.
No pump or site performance is inferred.""",
}


def public(profile, initial, label, code):
  r = profile["recipe"]
  budget = profile["budget"]
  return dict(
    format="texsys.transfer.public/1",
    subject=label,
    code=code,
    origin=profile["source"]["origin"],
    domain="keyboard" if r["field"] == "matrix" else "aidc",
    kind=r["family"],
    initial=initial,
    observed=r["observed"],
    study=r["study"],
    contract=profile["digest"],
    resources=dict(
      agent_s=budget["wall_s"], bytes=budget["bytes"], cpus=budget["cpu"], memory_mb=budget["memory_mb"], verifier_s=60
    ),
  )


def instruction(task, record):
  return f"""# {task}

{DESIGNS[record["kind"]]}

Input is available in /work/public/record.json. The numeric assumptions in study belong to the
exercise. Only observed is derived from the cited source. Rework the failing initial design.
The design object has the sole key "plan". Use integer JSON numbers throughout. The feasibility
reward is binary. Quality is measured separately on feasible designs.

Save the design object to /work/out/design.json. Run /work/public/check.sh for diagnostics.
When using a data-only agent interface, use its submission envelope and let it write the file.
"""
