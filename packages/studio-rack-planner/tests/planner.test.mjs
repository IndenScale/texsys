import assert from "node:assert/strict";
import test from "node:test";
import {
  defaults,
  plan,
  planSummary,
  readSource,
  resolveSelection,
  targetSelection,
  writeSource,
} from "../src/texsys_studio_rack_planner/assets/planner.ts";

test("default placement, reserved U, dual-feed loads, unique endpoint schedule", () => {
  const result = plan(defaults);
  assert.deepEqual(result, plan({ ...defaults }));
  assert.deepEqual(result.issues, []);
  assert.equal(result.installed, 12);
  assert.equal(result.racks.length, 2);
  assert.equal(result.cables.filter((c) => c.kind === "data").length, 12);
  assert.equal(result.cables.filter((c) => c.medium === "cat6a").length, 14);
  assert.equal(result.cables.filter((c) => c.medium === "power").length, 32);
  const endpoints = result.cables.flatMap((c) => [c.from, c.to]);
  assert.equal(new Set(endpoints).size, endpoints.length);
  for (const r of result.racks) {
    const sorted = r.devices.toSorted((a, b) => a.u - b.u);
    for (let i = 1; i < sorted.length; i++)
      assert.ok(sorted[i].u >= sorted[i - 1].u + sorted[i - 1].height + defaults.gapU);
    const bottomSwitch = sorted.find((d) => d.kind === "management");
    const topServer = sorted.filter((d) => d.kind.startsWith("server")).at(-1);
    assert.ok(bottomSwitch.u - (topServer.u + topServer.height) >= r.reservedU + defaults.gapU);
    assert.deepEqual(r.feedWatts, [r.watts, r.watts]);
    assert.equal(
      r.watts,
      r.devices.reduce((sum, d) => sum + d.watts, 0),
    );
  }
});

test("row-head equipment, copper service and single-fed loads", () => {
  const input = {
    ...defaults,
    rackCount: 3,
    topology: "row",
    management: false,
    dualPower: false,
    dataMedium: "cat6a",
  };
  const result = plan(input);
  assert.deepEqual(result.issues, []);
  assert.deepEqual(
    result.racks[0].devices.map((d) => d.kind),
    ["data"],
  );
  const data = result.cables.filter((c) => c.kind === "data");
  assert.equal(data.length, 12);
  assert.ok(
    data.every((c) => c.medium === "cat6a" && c.toRack === "R01" && c.fromRack !== c.toRack),
  );
  assert.ok(!result.cables.some((c) => c.kind === "management"));
  for (const r of result.racks) assert.equal(r.feedWatts[0] + r.feedWatts[1], r.watts);
});

test("physical port and outlet shortages report unmet counts and never fabricate endpoints", () => {
  const result = plan({
    ...defaults,
    rackCount: 1,
    gapU: 0,
    reservePct: 0,
    pduOutlets: 4,
    switchPorts: 4,
    feeds: 1,
    pduKW: 1,
  });
  const codes = new Set(result.issues.map((i) => i.code));
  for (const code of ["feed", "port", "outlets", "watts"]) assert.ok(codes.has(code));
  assert.equal(result.cables.filter((c) => c.kind === "power").length, 4);
  assert.equal(result.cables.filter((c) => c.kind === "data").length, 4);
  assert.equal(result.cables.filter((c) => c.kind === "management").length, 4);
  assert.ok(result.cables.every((c) => !c.to.includes("PDU-B")));
});

test("capacity reserve crosses a port or failover limit before physical exhaustion", () => {
  const input = {
    ...defaults,
    rackCount: 1,
    rackUnits: 42,
    servers1U: 4,
    servers2U: 0,
    switchPorts: 5,
    management: false,
    pduKW: 2,
    pduOutlets: 6,
    reservePct: 25,
  };
  const result = plan(input);
  const codes = result.issues.map((i) => i.code);
  assert.ok(codes.includes("port-reserve"));
  assert.ok(codes.includes("outlet-reserve"));
  assert.ok(codes.includes("watts"));
  assert.equal(result.cables.filter((c) => c.kind === "data").length, 4);
  assert.ok(!plan({ ...input, reservePct: 0 }).issues.length);
});

test("empty inventory, dedicated head without a server rack, clearance overflow and malformed input", () => {
  assert.ok(
    plan({ ...defaults, servers1U: 0, servers2U: 0 }).issues.some((i) => i.code === "empty"),
  );
  const head = plan({ ...defaults, rackCount: 1, topology: "row" });
  assert.ok(head.issues.some((i) => i.code === "head"));
  assert.equal(head.missing.length, 12);
  const cramped = plan({ ...defaults, rackUnits: 12, gapU: 3, reservePct: 50 });
  assert.ok(cramped.issues.some((i) => i.code === "space"));
  assert.equal(cramped.installed + cramped.missing.length, 12);
  assert.deepEqual(readSource(writeSource(defaults)), defaults);
  assert.throws(() => readSource("{}"));
  assert.throws(() => plan({ ...defaults, servers1U: 1.5 }));
});

test("available management ports and PDU outlets take precedence over the lowest loaded rack", () => {
  const mixed = {
    ...defaults,
    rackCount: 2,
    servers2U: 1,
    servers1U: 5,
    management: true,
    reservePct: 0,
  };
  for (const input of [
    { ...mixed, switchPorts: 4 },
    { ...mixed, switchPorts: 5, reservePct: 20 },
    { ...mixed, pduOutlets: 5 },
    { ...mixed, pduOutlets: 6, reservePct: 15 },
  ]) {
    const result = plan(input);
    assert.deepEqual(
      result.racks.map((r) => r.serverCount),
      [3, 3],
    );
    assert.deepEqual(result.issues, []);
    assert.equal(result.cables.filter((c) => c.kind === "management").length, 8);
    assert.equal(result.cables.filter((c) => c.kind === "power").length, 20);
  }
});
test("single-fed switch and server loads use a feasible pair of 1 kW PDUs", () => {
  const result = plan({
    ...defaults,
    rackCount: 1,
    servers1U: 0,
    servers2U: 1,
    pduKW: 1,
    dualPower: false,
    reservePct: 0,
  });
  assert.deepEqual(result.issues, []);
  assert.deepEqual(result.racks[0].feedWatts, [850, 330]);
  const power = result.cables.filter((c) => c.kind === "power");
  assert.equal(power.length, 3);
  assert.equal(new Set(power.map((c) => c.to)).size, 3);
  assert.ok(power.every((c) => c.from.endsWith("/PSU1")));
});

test("selection resolution tracks relocated devices, inspects PDUs and flags missing ports", () => {
  const twoRack = plan(defaults);
  const srv2 = resolveSelection(twoRack, defaults, { rack: "R01", device: "SRV-002" });
  assert.equal(srv2.kind, "device");
  // SRV-002 is installed in R02; resolving with stale rack R01 still finds R02 accurately.
  assert.equal(srv2.rack.id, "R02");
  assert.equal(srv2.device.id, "SRV-002");
  assert.deepEqual(srv2.missingLinks, []);
  assert.ok(srv2.linkedIds.has("SW-R02"));
  assert.ok(srv2.linkedIds.has("R02-PDU-A"));

  const pduB = resolveSelection(twoRack, defaults, { rack: "R02", device: "R02-PDU-B" });
  assert.equal(pduB.kind, "pdu");
  assert.equal(pduB.feedIndex, 1);
  assert.equal(pduB.ports.length, 8);

  // Switching to 1 feed degrades R02-PDU-B cleanly to R02-PDU-A and never falsely claims outlet shortage when outlets suffice (#16).
  const oneFeedInputs = { ...defaults, feeds: 1 };
  const oneFeed = plan(oneFeedInputs);
  const fallbackPdu = resolveSelection(oneFeed, oneFeedInputs, {
    rack: "R02",
    device: "R02-PDU-B",
  });
  assert.equal(fallbackPdu.kind, "pdu");
  assert.equal(fallbackPdu.pduId, "R02-PDU-A");
  const oneFeedSrv = resolveSelection(oneFeed, oneFeedInputs, {
    rack: "R01",
    device: "SRV-001",
  });
  assert.equal(oneFeedSrv.kind, "device");
  assert.deepEqual(oneFeedSrv.missingLinks, []);
  assert.ok(oneFeedSrv.issues.some((i) => i.code === "feed"));

  // Clearance-constrained space summary reflects gap envelope and redundancy summary uses non-inverted feed counts (#17).
  const gapConstrainedInputs = { ...defaults, rackCount: 1, gapU: 3, servers1U: 20, servers2U: 0 };
  const gapConstrained = plan(gapConstrainedInputs);
  const gapSummary = planSummary(gapConstrainedInputs, gapConstrained);
  assert.equal(gapSummary.checks.space.passed, false);
  assert.ok(gapSummary.checks.space.used > 25);
  const redSummary = planSummary(oneFeedInputs, oneFeed);
  assert.equal(redSummary.checks.redundancy.passed, false);
  assert.equal(redSummary.checks.redundancy.used, 1);
  assert.equal(redSummary.checks.redundancy.allowance, 2);

  // Shortages report exact missing device links on unallocated servers.
  const starvedInputs = {
    ...defaults,
    rackCount: 1,
    servers2U: 0,
    servers1U: 6,
    switchPorts: 4,
    pduOutlets: 4,
    reservePct: 0,
  };
  const starved = plan(starvedInputs);
  const lastServer = resolveSelection(starved, starvedInputs, {
    rack: "R01",
    device: "SRV-006",
  });
  assert.equal(lastServer.kind, "device");
  assert.deepEqual(lastServer.missingLinks, ["data", "management", "power"]);

  assert.deepEqual(targetSelection(twoRack, "R02-PDU-B/04"), {
    rack: "R02",
    device: "R02-PDU-B",
  });
  assert.deepEqual(targetSelection(twoRack, "SW-R02/SFP01"), {
    rack: "R02",
    device: "SW-R02",
  });

  const summary = planSummary(defaults, twoRack);
  assert.equal(summary.totalWatts, 9060);
  assert.equal(summary.interRackCables, 0);
  assert.equal(summary.checks.power.passed, true);
});
