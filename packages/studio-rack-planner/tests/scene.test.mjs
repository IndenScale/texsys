import assert from "node:assert/strict";
import test from "node:test";
import { build } from "esbuild-wasm";
import { defaults, plan } from "../src/texsys_studio_rack_planner/assets/planner.ts";

const { outputFiles } = await build({
  entryPoints: [
    new URL("../src/texsys_studio_rack_planner/assets/scene.ts", import.meta.url).pathname,
  ],
  format: "esm",
  bundle: true,
  platform: "browser",
  write: false,
});
const { buildRackScene } = await import(
  "data:text/javascript;base64," + Buffer.from(outputFiles[0].contents).toString("base64")
);

function segmentPenetratesBox(p0, p1, box, eps = 1e-4) {
  const min = [
    box.center[0] - box.size[0] / 2 + eps,
    box.center[1] - box.size[1] / 2 + eps,
    box.center[2] - box.size[2] / 2 + eps,
  ];
  const max = [
    box.center[0] + box.size[0] / 2 - eps,
    box.center[1] + box.size[1] / 2 - eps,
    box.center[2] + box.size[2] / 2 - eps,
  ];
  if (min[0] >= max[0] || min[1] >= max[1] || min[2] >= max[2]) return false;

  let tMin = 0;
  let tMax = 1;
  for (let axis = 0; axis < 3; axis++) {
    const d = p1[axis] - p0[axis];
    if (Math.abs(d) < 1e-9) {
      if (p0[axis] <= min[axis] || p0[axis] >= max[axis]) return false;
    } else {
      let t1 = (min[axis] - p0[axis]) / d;
      let t2 = (max[axis] - p0[axis]) / d;
      if (t1 > t2) [t1, t2] = [t2, t1];
      tMin = Math.max(tMin, t1);
      tMax = Math.min(tMax, t2);
      if (tMin >= tMax) return false;
    }
  }
  return tMax - tMin > 1e-5;
}

function assertZeroCablePenetrations(scene) {
  const obstacles = [];
  for (const rack of scene.racks) {
    for (const dev of rack.devices) {
      obstacles.push({ id: dev.id, box: dev.chassis });
      obstacles.push({ id: `${dev.id}:bezel`, box: dev.bezel });
    }
    for (const pdu of rack.pdus) {
      obstacles.push({ id: pdu.id, box: pdu.body });
    }
  }

  for (const cable of scene.cables) {
    for (let i = 0; i < cable.points.length - 1; i++) {
      const a = cable.points[i];
      const b = cable.points[i + 1];
      for (const obs of obstacles) {
        assert.equal(
          segmentPenetratesBox(a, b, obs.box),
          false,
          `cable ${cable.id} segment ${i} (${JSON.stringify(a)} -> ${JSON.stringify(b)}) penetrated ${obs.id}`,
        );
      }

      // If a vertical segment crosses topCap Z, it must pass inside a cableTray riser throat.
      if (cable.interRack && scene.cableTray) {
        const zLow = Math.min(a[2], b[2]);
        const zHigh = Math.max(a[2], b[2]);
        const capTop = scene.cabinetHeight;
        const capBottom = capTop - 0.05;
        if (zLow < capTop - 1e-4 && zHigh > capBottom + 1e-4) {
          assert.equal(a[0], b[0]);
          assert.equal(a[1], b[1]);
          const insideRiser = scene.cableTray.risers.some(
            (r) =>
              Math.abs(a[0] - r.center[0]) <= r.size[0] / 2 &&
              Math.abs(a[1] - r.center[1]) <= r.size[1] / 2,
          );
          assert.ok(
            insideRiser,
            `cable ${cable.id} crossed cabinet topCap outside riser throat at (${a[0]}, ${a[1]})`,
          );
        }
      }
    }
  }
}

test("3D rack scene builds non-overlapping chassis, dual PDUs, reserve blocks and collision-free cables", () => {
  const result = plan(defaults);
  const scene = buildRackScene(defaults, result);
  assert.equal(scene.racks.length, 2);
  assert.ok(scene.cableTray);
  assert.equal(scene.cables.length, result.cables.length);
  assert.ok(scene.cables.every((c) => !c.interRack));

  for (const rack of scene.racks) {
    assert.equal(rack.role, "equipment");
    assert.equal(rack.pdus.length, 2);
    assert.ok(rack.reserve && rack.reserve.units === 9);
    assert.ok(rack.labelAnchor[2] > scene.cabinetHeight + 0.14);
    assert.ok(rack.frontLabelAnchor[1] < -scene.cabinetDepth / 2);

    const ordered = [...rack.devices].sort((a, b) => a.chassis.center[2] - b.chassis.center[2]);
    for (let i = 1; i < ordered.length; i++) {
      const prevTop = ordered[i - 1].chassis.center[2] + ordered[i - 1].chassis.size[2] / 2;
      const currBottom = ordered[i].chassis.center[2] - ordered[i].chassis.size[2] / 2;
      assert.ok(currBottom > prevTop, `devices ${ordered[i - 1].id} and ${ordered[i].id} overlap`);
    }
  }

  for (const cable of scene.cables) {
    assert.ok(cable.points.length >= 5);
    for (const pt of cable.points) {
      assert.equal(pt.length, 3);
      assert.ok(pt.every(Number.isFinite));
    }
  }
  assertZeroCablePenetrations(scene);
});

test("row-head 3D topology routes inter-rack cables via rear corridor and riser throats without penetrating chassis", () => {
  for (const inputs of [
    {
      ...defaults,
      rackCount: 3,
      topology: "row",
      dataMedium: "cat6a",
      feeds: 1,
      dualPower: false,
    },
    {
      ...defaults,
      rackCount: 12,
      rackUnits: 52,
      servers1U: 96,
      servers2U: 48,
      switchPorts: 48,
      pduOutlets: 48,
      pduKW: 32,
      gapU: 0,
      reservePct: 10,
      topology: "row",
    },
  ]) {
    const result = plan(inputs);
    const scene = buildRackScene(inputs, result);
    assert.equal(scene.racks[0].role, "head");
    assert.equal(scene.racks[1].role, "equipment");

    const interRack = scene.cables.filter((c) => c.interRack);
    assert.ok(interRack.length >= 12);
    for (const cable of interRack) {
      assert.equal(cable.toRack, "R01");
      const maxZ = Math.max(...cable.points.map((p) => p[2]));
      assert.ok(
        maxZ > scene.cabinetHeight,
        `inter-rack cable ${cable.id} must route through overhead tray above cabinet top`,
      );
    }
    assertZeroCablePenetrations(scene);
  }
});
