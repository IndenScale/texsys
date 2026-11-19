import {
  endpointId,
  endpointPort,
  pduIdFor,
  type Cable,
  type Device,
  type Inputs,
  type Kind,
  type Plan,
} from "./planner";

export type Vec3 = [number, number, number];

export type BoxSpec = {
  center: Vec3;
  size: Vec3;
};

export type SceneDevice = {
  id: string;
  rackId: string;
  kind: Kind;
  u: number;
  heightU: number;
  watts: number;
  chassis: BoxSpec;
  bezel: BoxSpec;
  hasIssue: boolean;
};

export type ScenePdu = {
  id: string;
  rackId: string;
  feedIndex: 0 | 1;
  watts: number;
  maxWatts: number;
  safeWatts: number;
  outletsUsed: number;
  maxOutlets: number;
  loadRatio: number;
  overloaded: boolean;
  body: BoxSpec;
  meterFill: BoxSpec;
};

export type SceneRack = {
  id: string;
  index: number;
  role: "head" | "equipment";
  centerX: number;
  bounds: BoxSpec;
  plinth: BoxSpec;
  topCap: BoxSpec;
  interior: BoxSpec;
  reserve?: BoxSpec & { units: number };
  labelAnchor: Vec3;
  frontLabelAnchor: Vec3;
  hasIssue: boolean;
  devices: SceneDevice[];
  pdus: ScenePdu[];
};

export type SceneCable = {
  id: string;
  kind: Cable["kind"];
  medium: Cable["medium"];
  fromId: string;
  toId: string;
  fromRack: string;
  toRack: string;
  interRack: boolean;
  feedIndex?: 0 | 1;
  points: Vec3[];
};

export type RackSceneModel = {
  cabinetWidth: number;
  cabinetDepth: number;
  cabinetHeight: number;
  rowWidth: number;
  bounds: { min: Vec3; max: Vec3 };
  focusBounds: { min: Vec3; max: Vec3 };
  coldAisle: BoxSpec;
  hotAisle: BoxSpec;
  cableTray?: {
    railLeft: BoxSpec;
    railRight: BoxSpec;
    rungs: BoxSpec[];
    risers: BoxSpec[];
  };
  racks: SceneRack[];
  cables: SceneCable[];
};

export const EIA_U_METERS = 0.04445;
export const CABINET_WIDTH = 0.6;
export const CABINET_PITCH = 0.64;
export const CABINET_DEPTH = 1.07;
export const PLINTH_HEIGHT = 0.065;
export const TOP_CAP_HEIGHT = 0.05;
const MOUNT_FRONT_Y = -0.475;
const CHASSIS_WIDTH = 0.482;

const deviceDepth: Record<Kind, number> = {
  server2: 0.78,
  server1: 0.71,
  data: 0.48,
  management: 0.42,
};

function parseTrailingInt(text: string, fallback = 1): number {
  const match = /(\d+)$/.exec(text);
  return match ? Number(match[1]) : fallback;
}

export function buildRackScene(
  inputs: Inputs,
  result: Plan,
  issueTargets: ReadonlySet<string> = new Set(),
): RackSceneModel {
  const count = result.racks.length;
  const internalHeight = inputs.rackUnits * EIA_U_METERS;
  const cabinetHeight = PLINTH_HEIGHT + internalHeight + TOP_CAP_HEIGHT;
  const fraction = (100 - inputs.reservePct) / 100;
  const maxWatts = inputs.pduKW * 1000;
  const safeWatts = Math.floor(maxWatts * fraction);
  const safeOutlets = Math.floor(inputs.pduOutlets * fraction);

  const deviceLookup = new Map<
    string,
    { rackX: number; rearY: number; centerZ: number; device: Device; rackIndex: number }
  >();
  const pduLookup = new Map<
    string,
    { x: number; y: number; zMin: number; zMax: number; feedIndex: 0 | 1 }
  >();

  const racks: SceneRack[] = result.racks.map((rack, index) => {
    const centerX = (index - (count - 1) / 2) * CABINET_PITCH;
    const role: SceneRack["role"] = inputs.topology === "row" && index === 0 ? "head" : "equipment";

    const devices: SceneDevice[] = rack.devices.map((d) => {
      const zBottom = PLINTH_HEIGHT + (d.u - 1) * EIA_U_METERS + 0.0025;
      const zTop = PLINTH_HEIGHT + (d.u + d.height - 1) * EIA_U_METERS - 0.0025;
      const height = Math.max(0.016, zTop - zBottom);
      const centerZ = (zBottom + zTop) / 2;
      const depth = deviceDepth[d.kind];
      const centerY = MOUNT_FRONT_Y + depth / 2;
      const rearY = MOUNT_FRONT_Y + depth;

      deviceLookup.set(d.id, { rackX: centerX, rearY, centerZ, device: d, rackIndex: index });

      return {
        id: d.id,
        rackId: rack.id,
        kind: d.kind,
        u: d.u,
        heightU: d.height,
        watts: d.watts,
        chassis: {
          center: [centerX, centerY, centerZ],
          size: [CHASSIS_WIDTH, depth, height],
        },
        bezel: {
          center: [centerX, MOUNT_FRONT_Y - 0.008, centerZ],
          size: [CHASSIS_WIDTH + 0.012, 0.016, height + 0.001],
        },
        hasIssue: issueTargets.has(d.id),
      };
    });

    const pduZMin = PLINTH_HEIGHT + 0.05;
    const pduZMax = PLINTH_HEIGHT + internalHeight - 0.05;
    const pduHeight = Math.max(0.2, pduZMax - pduZMin);
    const pduCenterZ = (pduZMin + pduZMax) / 2;
    const pduY = CABINET_DEPTH / 2 - 0.065;

    const pdus: ScenePdu[] = Array.from({ length: inputs.feeds }, (_, feed) => {
      const feedIndex = (feed ? 1 : 0) as 0 | 1;
      const id = pduIdFor(rack.id, feedIndex);
      const pduX = centerX + (feedIndex === 0 ? -0.246 : 0.246);
      const watts = rack.feedWatts[feedIndex] ?? 0;
      const outletsUsed = rack.outlets[feedIndex] ?? 0;
      const loadRatio = maxWatts > 0 ? Math.min(1, watts / maxWatts) : 0;
      const overloaded = watts > safeWatts || outletsUsed > safeOutlets || issueTargets.has(id);
      const fillHeight = Math.max(0.018, pduHeight * Math.max(0.04, loadRatio));

      pduLookup.set(id, { x: pduX, y: pduY, zMin: pduZMin, zMax: pduZMax, feedIndex });

      return {
        id,
        rackId: rack.id,
        feedIndex,
        watts,
        maxWatts,
        safeWatts,
        outletsUsed,
        maxOutlets: inputs.pduOutlets,
        loadRatio,
        overloaded,
        body: {
          center: [pduX, pduY, pduCenterZ],
          size: [0.048, 0.046, pduHeight],
        },
        meterFill: {
          center: [pduX, pduY + 0.025, pduZMin + fillHeight / 2],
          size: [0.026, 0.008, fillHeight],
        },
      };
    });

    const reserveUnits =
      rack.reservedU > 0 && rack.reserveTopU > 0 ? Math.min(rack.reservedU, rack.reserveTopU) : 0;
    let reserve: SceneRack["reserve"];
    if (reserveUnits > 0) {
      const startU = rack.reserveTopU - reserveUnits + 1;
      const rBottom = PLINTH_HEIGHT + (startU - 1) * EIA_U_METERS + 0.004;
      const rTop = PLINTH_HEIGHT + rack.reserveTopU * EIA_U_METERS - 0.004;
      if (rTop > rBottom) {
        reserve = {
          units: reserveUnits,
          center: [centerX, -0.06, (rBottom + rTop) / 2],
          size: [CHASSIS_WIDTH - 0.01, 0.72, rTop - rBottom],
        };
      }
    }

    const rackHasIssue =
      issueTargets.has(rack.id) ||
      devices.some((d) => d.hasIssue) ||
      pdus.some((p) => p.overloaded);

    return {
      id: rack.id,
      index,
      role,
      centerX,
      bounds: {
        center: [centerX, 0, cabinetHeight / 2],
        size: [CABINET_WIDTH, CABINET_DEPTH, cabinetHeight],
      },
      plinth: {
        center: [centerX, 0, PLINTH_HEIGHT / 2],
        size: [CABINET_WIDTH - 0.01, CABINET_DEPTH - 0.02, PLINTH_HEIGHT],
      },
      topCap: {
        center: [centerX, 0, PLINTH_HEIGHT + internalHeight + TOP_CAP_HEIGHT / 2],
        size: [CABINET_WIDTH, CABINET_DEPTH, TOP_CAP_HEIGHT],
      },
      interior: {
        center: [centerX, 0, PLINTH_HEIGHT + internalHeight / 2],
        size: [CABINET_WIDTH - 0.03, CABINET_DEPTH - 0.03, internalHeight],
      },
      reserve,
      labelAnchor: [
        centerX,
        0,
        cabinetHeight + (count > 1 || inputs.topology === "row" ? 0.24 : 0.09),
      ],
      frontLabelAnchor: [centerX, -CABINET_DEPTH / 2 - 0.12, 0.02],
      hasIssue: rackHasIssue,
      devices,
      pdus,
    };
  });

  const rowSpan = (count - 1) * CABINET_PITCH + CABINET_WIDTH;
  const trayZ = cabinetHeight + 0.14;
  // Position rear cable ladder strictly behind deepest 2U server (+0.305) and ahead of 0U PDUs (+0.447).
  const trayY = 0.375;
  const trayWidth = rowSpan + 0.14;

  let cableTray: RackSceneModel["cableTray"];
  if (count > 1 || inputs.topology === "row") {
    const rungCount = Math.max(4, count * 3 + 1);
    const rungs: BoxSpec[] = Array.from({ length: rungCount }, (_, i) => {
      const x = -trayWidth / 2 + 0.06 + (i / (rungCount - 1)) * (trayWidth - 0.12);
      return {
        center: [x, trayY, trayZ],
        size: [0.018, 0.13, 0.012],
      };
    });
    const risers: BoxSpec[] = racks.map((r) => ({
      center: [r.centerX, trayY, cabinetHeight + 0.07],
      size: [0.16, 0.11, 0.14],
    }));
    cableTray = {
      railLeft: {
        center: [0, trayY - 0.065, trayZ + 0.012],
        size: [trayWidth, 0.018, 0.032],
      },
      railRight: {
        center: [0, trayY + 0.065, trayZ + 0.012],
        size: [trayWidth, 0.018, 0.032],
      },
      rungs,
      risers,
    };
  }

  const cables: SceneCable[] = [];
  for (const [cableIndex, cable] of result.cables.entries()) {
    const fromOwner = endpointId(cable.from);
    const toOwner = endpointId(cable.to);
    const fromPort = endpointPort(cable.from);
    const toPort = endpointPort(cable.to);
    const source = deviceLookup.get(fromOwner);
    if (!source) continue;

    if (cable.kind === "power") {
      const targetPdu = pduLookup.get(toOwner);
      if (!targetPdu) continue;
      const outletNumber = parseTrailingInt(toPort, 1);
      const outletRatio = inputs.pduOutlets > 1 ? (outletNumber - 0.5) / inputs.pduOutlets : 0.5;
      const outletZ = targetPdu.zMin + outletRatio * (targetPdu.zMax - targetPdu.zMin);
      const sideSign = targetPdu.feedIndex === 0 ? -1 : 1;
      const psuSign = fromPort.endsWith("2") ? 1 : -1;
      const psuX = source.rackX + psuSign * 0.13;
      const channelY = CABINET_DEPTH / 2 - 0.135 - (outletNumber % 3) * 0.008;

      cables.push({
        id: cable.id,
        kind: cable.kind,
        medium: cable.medium,
        fromId: fromOwner,
        toId: toOwner,
        fromRack: cable.fromRack,
        toRack: cable.toRack,
        interRack: false,
        feedIndex: targetPdu.feedIndex,
        points: [
          [psuX, source.rearY, source.centerZ],
          [psuX, channelY, source.centerZ],
          [targetPdu.x - sideSign * 0.035, channelY, source.centerZ],
          [targetPdu.x - sideSign * 0.035, channelY, outletZ],
          [targetPdu.x, targetPdu.y - 0.024, outletZ],
        ],
      });
      continue;
    }

    const dest = deviceLookup.get(toOwner);
    if (!dest) continue;
    const portNum = parseTrailingInt(toPort, cableIndex + 1);
    const isData = cable.kind === "data";
    const srcX = source.rackX + (isData ? -0.05 : 0.05);
    const swSpread = Math.min(
      0.18,
      ((portNum - 1) / Math.max(1, inputs.switchPorts - 1) - 0.5) * 0.34,
    );
    const dstX = dest.rackX + swSpread;
    const interRack = cable.fromRack !== cable.toRack;

    if (!interRack) {
      const channelX = source.rackX + (isData ? -0.195 : 0.195);
      const channelY = 0.352 + (isData ? -0.014 : 0.014) + (portNum % 4) * 0.003;
      cables.push({
        id: cable.id,
        kind: cable.kind,
        medium: cable.medium,
        fromId: fromOwner,
        toId: toOwner,
        fromRack: cable.fromRack,
        toRack: cable.toRack,
        interRack: false,
        points: [
          [srcX, source.rearY, source.centerZ],
          [srcX, channelY, source.centerZ],
          [channelX, channelY, source.centerZ],
          [channelX, channelY, dest.centerZ],
          [dstX, channelY, dest.centerZ],
          [dstX, dest.rearY, dest.centerZ],
        ],
      });
    } else {
      const laneY = trayY + (isData ? -0.024 : 0.024) + ((portNum % 5) - 2) * 0.004;
      const laneZ = trayZ + 0.016 + (isData ? 0.012 : 0.004) + (portNum % 3) * 0.004;
      const riserSrcX = source.rackX + (isData ? -0.032 : 0.032);
      const riserDstX =
        dest.rackX +
        Math.max(
          -0.055,
          Math.min(0.055, ((portNum - 1) / Math.max(1, inputs.switchPorts - 1) - 0.5) * 0.11),
        );
      cables.push({
        id: cable.id,
        kind: cable.kind,
        medium: cable.medium,
        fromId: fromOwner,
        toId: toOwner,
        fromRack: cable.fromRack,
        toRack: cable.toRack,
        interRack: true,
        points: [
          [srcX, source.rearY, source.centerZ],
          [srcX, laneY, source.centerZ],
          [riserSrcX, laneY, source.centerZ],
          [riserSrcX, laneY, laneZ],
          [riserDstX, laneY, laneZ],
          [riserDstX, laneY, dest.centerZ],
          [dstX, laneY, dest.centerZ],
          [dstX, dest.rearY, dest.centerZ],
        ],
      });
    }
  }

  const aisleWidth = Math.max(1.2, rowSpan + 0.36);
  const topBound = cableTray ? trayZ + 0.06 : cabinetHeight + 0.06;
  const halfRow = rowSpan / 2 + 0.06;

  return {
    cabinetWidth: CABINET_WIDTH,
    cabinetDepth: CABINET_DEPTH,
    cabinetHeight,
    rowWidth: rowSpan,
    bounds: {
      min: [-aisleWidth / 2, -CABINET_DEPTH / 2 - 0.52, 0],
      max: [aisleWidth / 2, CABINET_DEPTH / 2 + 0.52, topBound],
    },
    focusBounds: {
      min: [-halfRow, -CABINET_DEPTH / 2 - 0.06, 0],
      max: [halfRow, CABINET_DEPTH / 2 + 0.06, topBound + 0.08],
    },
    coldAisle: {
      center: [0, -CABINET_DEPTH / 2 - 0.3, 0.003],
      size: [aisleWidth, 0.48, 0.006],
    },
    hotAisle: {
      center: [0, CABINET_DEPTH / 2 + 0.3, 0.003],
      size: [aisleWidth, 0.48, 0.006],
    },
    cableTray,
    racks,
    cables,
  };
}
