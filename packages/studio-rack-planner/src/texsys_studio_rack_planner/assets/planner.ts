/** Deterministic 19-inch installation study. Values in this catalog are planning assumptions. */
export const profile = {
  server1: { height: 1, watts: 400 },
  server2: { height: 2, watts: 850 },
  data: { height: 1, watts: 250 },
  management: { height: 1, watts: 80 },
} as const;

export const numericLimits = {
  rackCount: [1, 12],
  rackUnits: [12, 52],
  servers1U: [0, 192],
  servers2U: [0, 192],
  switchPorts: [4, 48],
  pduKW: [1, 32],
  pduOutlets: [4, 48],
  gapU: [0, 3],
  reservePct: [0, 50],
} as const;
export type NumericKey = keyof typeof numericLimits;
export type Inputs = Record<NumericKey, number> & {
  topology: "tor" | "row";
  dataMedium: "cat6a" | "om4";
  management: boolean;
  dualPower: boolean;
  feeds: 1 | 2;
};
export const defaults: Inputs = {
  rackCount: 2,
  rackUnits: 42,
  servers1U: 4,
  servers2U: 8,
  switchPorts: 24,
  pduKW: 8,
  pduOutlets: 24,
  gapU: 1,
  reservePct: 20,
  topology: "tor",
  dataMedium: "om4",
  management: true,
  dualPower: true,
  feeds: 2,
};
export const sourcePath = "rack-plan.json";
export const schema = "texsys.rack-plan/v1";
function inputProblem(value: unknown): string | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "inputs = object";
  const v = value as Inputs;
  for (const [key, [min, max]] of Object.entries(numericLimits)) {
    const n = v[key as NumericKey];
    if (!Number.isInteger(n) || n < min || n > max)
      return `inputs.${key} = integer [${min}, ${max}]`;
  }
  if (!["tor", "row"].includes(v.topology)) return "inputs.topology = tor | row";
  if (!["cat6a", "om4"].includes(v.dataMedium)) return "inputs.dataMedium = cat6a | om4";
  if (![1, 2].includes(v.feeds)) return "inputs.feeds = 1 | 2";
  if (typeof v.management !== "boolean") return "inputs.management = true | false";
  if (typeof v.dualPower !== "boolean") return "inputs.dualPower = true | false";
}
export function validInputs(value: unknown): value is Inputs {
  return inputProblem(value) === undefined;
}
export function inputsEqual(a: Inputs, b: Inputs): boolean {
  return (
    a.rackCount === b.rackCount &&
    a.rackUnits === b.rackUnits &&
    a.servers1U === b.servers1U &&
    a.servers2U === b.servers2U &&
    a.switchPorts === b.switchPorts &&
    a.pduKW === b.pduKW &&
    a.pduOutlets === b.pduOutlets &&
    a.gapU === b.gapU &&
    a.reservePct === b.reservePct &&
    a.topology === b.topology &&
    a.dataMedium === b.dataMedium &&
    a.management === b.management &&
    a.dualPower === b.dualPower &&
    a.feeds === b.feeds
  );
}
export function readSource(text: string): Inputs {
  const document = JSON.parse(text);
  const problem =
    document?.schema === schema ? inputProblem(document.inputs) : "schema = " + schema;
  if (problem) throw new Error("invalid-rack-source", { cause: problem });
  return document.inputs;
}
export function writeSource(inputs: Inputs) {
  return JSON.stringify({ schema, inputs }, null, 2) + "\n";
}

export type Kind = keyof typeof profile;
export type Device = { id: string; kind: Kind; u: number; height: number; watts: number };
export type Rack = {
  id: string;
  devices: Device[];
  serverCount: number;
  usedU: number;
  reservedU: number;
  reserveTopU: number;
  watts: number;
  feedWatts: number[];
  outlets: number[];
};
export type Cable = {
  id: string;
  kind: "data" | "management" | "power";
  medium: "cat6a" | "om4" | "power";
  from: string;
  to: string;
  fromRack: string;
  toRack: string;
};
export type Check = "space" | "network" | "power" | "redundancy";
export type Issue = {
  code:
    | "head"
    | "space"
    | "switch-space"
    | "port"
    | "port-reserve"
    | "watts"
    | "outlets"
    | "outlet-reserve"
    | "feed"
    | "empty";
  category: Check;
  target: string;
  count: number;
  limit: number;
};
const pad = (n: number) => String(n).padStart(2, "0");
export const isServer = (d: Device) => d.kind === "server1" || d.kind === "server2";
export const pduIdFor = (rackId: string, feedIndex: number) =>
  `${rackId}-PDU-${feedIndex ? "B" : "A"}`;
export function parsePduId(
  id: string | undefined,
): { rackId: string; feedIndex: 0 | 1 } | undefined {
  if (!id) return undefined;
  const match = /^(R\d+)-PDU-([AB])$/.exec(id);
  if (!match) return undefined;
  return { rackId: match[1], feedIndex: match[2] === "B" ? 1 : 0 };
}

export function plan(input: Inputs) {
  if (!validInputs(input)) throw new RangeError("invalid-rack-inputs");
  const fraction = (100 - input.reservePct) / 100;
  const maxWatts = input.pduKW * 1000;
  const safeWatts = Math.floor(maxWatts * fraction);
  const safeOutlets = Math.floor(input.pduOutlets * fraction);
  const safePorts = Math.floor(input.switchPorts * fraction);
  // A reserve shortfall ranks after a feasible fit; exceeding a physical limit ranks last.
  function penalty(used: number, maximum: number, allowance: number) {
    if (used > maximum) return 2 + (used - maximum) / maximum;
    if (used > allowance) return 1 + (used - allowance) / maximum;
    return 0;
  }
  function allocatePower(
    devices: readonly Device[],
    wire?: (d: Device, feed: number, n: number) => void,
  ) {
    const loads: number[] = Array(input.feeds).fill(0);
    const outlets: number[] = Array(input.feeds).fill(0);
    const allFeeds = [...loads.keys()];
    const score = (feed: number, watts: number, plugs: number) =>
      Math.max(
        penalty(loads[feed] + watts, maxWatts, safeWatts),
        penalty(outlets[feed] + plugs, input.pduOutlets, safeOutlets),
      );
    // Allocate large single-fed loads first so two small switches do not fragment both feeds.
    const ordered =
      input.dualPower || input.feeds === 1
        ? devices
        : [...devices].sort((a, b) => b.watts - a.watts);
    for (const d of ordered) {
      let feeds = allFeeds;
      if (!input.dualPower) {
        let chosen = 0;
        for (const feed of allFeeds.slice(1)) {
          const risk = score(feed, d.watts, 1),
            best = score(chosen, d.watts, 1);
          if (risk < best || (risk === best && loads[feed] < loads[chosen])) chosen = feed;
        }
        feeds = [chosen];
      }
      for (const feed of feeds) {
        loads[feed] += d.watts;
        const outlet = ++outlets[feed];
        if (outlet <= input.pduOutlets) wire?.(d, feed, outlet);
      }
    }
    return { loads, outlets, penalty: Math.max(...allFeeds.map((feed) => score(feed, 0, 0))) };
  }
  const racks: Rack[] = Array.from({ length: input.rackCount }, (_, i) => ({
    id: "R" + pad(i + 1),
    devices: [],
    serverCount: 0,
    usedU: 0,
    reserveTopU: input.rackUnits,
    reservedU: Math.ceil((input.rackUnits * input.reservePct) / 100),
    watts: 0,
    feedWatts: Array(input.feeds).fill(0),
    outlets: Array(input.feeds).fill(0),
  }));
  const issues: Issue[] = [];
  const cables: Cable[] = [];
  const missing: string[] = [];
  function issue(category: Check, code: Issue["code"], target: string, count = 0, limit = 0) {
    issues.push({ category, code, target, count, limit });
  }
  function install(rack: Rack, id: string, kind: Kind, u: number) {
    const device = { id, kind, u, ...profile[kind] };
    rack.devices.push(device);
    rack.usedU += device.height;
    rack.watts += device.watts;
    return device;
  }
  function connect(
    kind: Cable["kind"],
    medium: Cable["medium"],
    fromRack: Rack,
    from: string,
    toRack: Rack,
    to: string,
  ) {
    cables.push({
      id: "C" + String(cables.length + 1).padStart(3, "0"),
      kind,
      medium,
      from,
      to,
      fromRack: fromRack.id,
      toRack: toRack.id,
    });
  }
  // A row-head cabinet is dedicated to the switches, and is part of rackCount.
  const access = input.topology === "row" ? racks.slice(0, 1) : racks;
  for (const rack of access) {
    install(rack, "SW-" + rack.id, "data", input.rackUnits);
    if (input.management)
      install(rack, "MG-" + rack.id, "management", input.rackUnits - 1 - input.gapU);
  }
  for (const rack of access) {
    const lowestSwitch = rack.devices.at(-1)!;
    rack.reserveTopU = lowestSwitch.u - 1 - (input.topology === "tor" ? input.gapU : 0);
    if (rack.reserveTopU < rack.reservedU) issue("space", "switch-space", rack.id);
  }
  const servers = input.topology === "row" ? racks.slice(1) : racks;
  const requested = input.servers1U + input.servers2U;
  if (!requested) issue("space", "empty", "");
  if (requested && !servers.length) issue("space", "head", racks[0].id);
  // Largest devices first, spread installations evenly; preserve a contiguous spare U band.
  let number = 0;
  for (const kind of ["server2", "server1"] as const) {
    const count = kind === "server2" ? input.servers2U : input.servers1U;
    for (let n = 0; n < count; n++) {
      const id = "SRV-" + String(++number).padStart(3, "0");
      let best: { rack: Rack; u: number; penalty: number } | undefined;
      for (const rack of servers) {
        const previous = rack.devices.at(-1);
        const u = previous && isServer(previous) ? previous.u + previous.height + input.gapU : 1;
        const ceiling = rack.reserveTopU - rack.reservedU;
        if (u + profile[kind].height - 1 > ceiling) continue;
        const demand = rack.serverCount + 1 + Number(input.management);
        // Row-head port capacity is shared by all server racks, so it cannot favor one candidate.
        const portPenalty =
          input.topology === "tor" ? penalty(demand, input.switchPorts, safePorts) : 0;
        const power = allocatePower([...rack.devices, { id, kind, u, ...profile[kind] }]);
        const risk = Math.max(portPenalty, power.penalty);
        if (!best || risk < best.penalty || (risk === best.penalty && rack.watts < best.rack.watts))
          best = { rack, u, penalty: risk };
      }
      if (best) {
        install(best.rack, id, kind, best.u);
        best.rack.serverCount++;
      } else missing.push(id);
    }
  }
  if (missing.length && servers.length) issue("space", "space", "", missing.length, requested);
  for (const rack of access) {
    const members = input.topology === "row" ? servers : [rack];
    for (const role of ["data", "management"] as const) {
      const sw = rack.devices.find((d) => d.kind === role);
      if (!sw) continue;
      // The management switch also manages the data switch.
      const peers = members.flatMap((r) => r.devices.filter(isServer).map((d) => ({ r, d })));
      if (role === "management") peers.unshift({ r: rack, d: rack.devices[0] });
      if (peers.length > input.switchPorts)
        issue("network", "port", sw.id, peers.length, input.switchPorts);
      else if (peers.length > safePorts)
        issue("network", "port-reserve", sw.id, peers.length, safePorts);
      const medium = role === "data" ? input.dataMedium : "cat6a";
      for (const [i, { r, d }] of peers.slice(0, input.switchPorts).entries()) {
        const from = role === "data" ? (medium === "om4" ? "SFP1" : "ETH1") : "MGMT";
        const to = (medium === "om4" ? "SFP" : "GE") + pad(i + 1);
        connect(role, medium, r, d.id + "/" + from, rack, sw.id + "/" + to);
      }
    }
  }
  for (const rack of racks) {
    if (input.dualPower && input.feeds === 1 && rack.devices.length)
      issue("redundancy", "feed", rack.id, rack.devices.length);
    // Dual-feed service must retain headroom at full rack load after losing either feed.
    const power = allocatePower(rack.devices, (d, feed, n) => {
      connect(
        "power",
        "power",
        rack,
        d.id + "/PSU" + (input.dualPower ? feed + 1 : 1),
        rack,
        rack.id + "-PDU-" + (feed ? "B" : "A") + "/" + pad(n),
      );
    });
    rack.feedWatts = power.loads;
    rack.outlets = power.outlets;
    for (const [feed, watts] of rack.feedWatts.entries()) {
      const target = rack.id + "-PDU-" + (feed ? "B" : "A");
      if (watts > safeWatts) issue("power", "watts", target, watts, safeWatts);
      if (rack.outlets[feed] > input.pduOutlets)
        issue("power", "outlets", target, rack.outlets[feed], input.pduOutlets);
      else if (rack.outlets[feed] > safeOutlets)
        issue("power", "outlet-reserve", target, rack.outlets[feed], safeOutlets);
    }
  }
  return { racks, cables, issues, missing, requested, installed: requested - missing.length };
}
export type Plan = ReturnType<typeof plan>;

/** The editor export and the headless check produce exactly the same record. */
export function installationRecord(inputs: Inputs, result: Plan) {
  return {
    schema: schema + "/installation",
    inputs,
    catalog: profile,
    status: result.issues.length ? "unmet" : "satisfied",
    ...result,
  };
}

export type Selection = { rack: string; device?: string };
export type MissingDeviceLink = "data" | "management" | "power";
export type ConnectedPort = {
  cable: Cable;
  localPort: string;
  peerEndpoint: string;
  peerId: string;
  peerRack: string;
};
export type ResolvedSelection =
  | {
      kind: "rack";
      rack: Rack;
      issues: Issue[];
      cableCount: number;
      linkedIds: ReadonlySet<string>;
    }
  | {
      kind: "device";
      rack: Rack;
      device: Device;
      ports: ConnectedPort[];
      missingLinks: MissingDeviceLink[];
      issues: Issue[];
      linkedIds: ReadonlySet<string>;
    }
  | {
      kind: "pdu";
      rack: Rack;
      pduId: string;
      feedIndex: 0 | 1;
      watts: number;
      safeWatts: number;
      maxWatts: number;
      outletsUsed: number;
      safeOutlets: number;
      maxOutlets: number;
      ports: ConnectedPort[];
      issues: Issue[];
      linkedIds: ReadonlySet<string>;
    };

export function endpointId(endpoint: string): string {
  return endpoint.split("/")[0] ?? endpoint;
}

export function endpointPort(endpoint: string): string {
  return endpoint.split("/")[1] ?? "";
}

/** Resolve any target identifier (rack, device, PDU, or port endpoint) to a valid Selection. */
export function targetSelection(result: Plan, rawTarget: string): Selection {
  const id = endpointId(rawTarget.trim());
  const pdu = parsePduId(id);
  if (pdu) {
    const rack = result.racks.find((r) => r.id === pdu.rackId) ?? result.racks[0];
    return { rack: rack.id, device: pduIdFor(rack.id, pdu.feedIndex) };
  }
  const directRack = result.racks.find((r) => r.id === id);
  if (directRack) return { rack: directRack.id };
  for (const rack of result.racks) {
    if (rack.devices.some((d) => d.id === id)) return { rack: rack.id, device: id };
  }
  return { rack: result.racks[0]?.id ?? "R01" };
}

function portsForOwner(cables: readonly Cable[], ownerId: string): ConnectedPort[] {
  const prefix = ownerId + "/";
  const ports: ConnectedPort[] = [];
  for (const cable of cables) {
    if (cable.from.startsWith(prefix)) {
      const peerEndpoint = cable.to;
      ports.push({
        cable,
        localPort: endpointPort(cable.from),
        peerEndpoint,
        peerId: endpointId(peerEndpoint),
        peerRack: cable.toRack,
      });
    } else if (cable.to.startsWith(prefix)) {
      const peerEndpoint = cable.from;
      ports.push({
        cable,
        localPort: endpointPort(cable.to),
        peerEndpoint,
        peerId: endpointId(peerEndpoint),
        peerRack: cable.fromRack,
      });
    }
  }
  return ports;
}

export function missingDeviceLinks(
  inputs: Inputs,
  device: Device,
  ports: readonly ConnectedPort[],
): MissingDeviceLink[] {
  const missing: MissingDeviceLink[] = [];
  if (isServer(device)) {
    if (!ports.some((p) => p.cable.kind === "data")) missing.push("data");
    if (inputs.management && !ports.some((p) => p.cable.kind === "management"))
      missing.push("management");
  } else if (device.kind === "data" && inputs.management) {
    if (!ports.some((p) => p.cable.kind === "management")) missing.push("management");
  }
  const expectedPower = inputs.dualPower ? Math.min(2, inputs.feeds) : 1;
  const actualPower = ports.filter((p) => p.cable.kind === "power").length;
  if (actualPower < expectedPower) missing.push("power");
  return missing;
}

/** Deterministically resolve a UI selection even after rack counts or placements change. */
export function resolveSelection(
  result: Plan,
  inputs: Inputs,
  selection: Selection,
): ResolvedSelection {
  const fraction = (100 - inputs.reservePct) / 100;
  const maxWatts = inputs.pduKW * 1000;
  const safeWatts = Math.floor(maxWatts * fraction);
  const safeOutlets = Math.floor(inputs.pduOutlets * fraction);

  if (selection.device) {
    const pdu = parsePduId(selection.device);
    if (pdu) {
      const rack = result.racks.find((r) => r.id === pdu.rackId);
      if (rack) {
        const feedIndex: 0 | 1 = pdu.feedIndex < inputs.feeds ? pdu.feedIndex : 0;
        const pduId = pduIdFor(rack.id, feedIndex);
        const ports = portsForOwner(result.cables, pduId);
        const linkedIds = new Set<string>([pduId, ...ports.map((p) => p.peerId)]);
        const issues = result.issues.filter(
          (i) => i.target === pduId || (i.category === "redundancy" && i.target === rack.id),
        );
        return {
          kind: "pdu",
          rack,
          pduId,
          feedIndex,
          watts: rack.feedWatts[feedIndex] ?? 0,
          safeWatts,
          maxWatts,
          outletsUsed: rack.outlets[feedIndex] ?? 0,
          safeOutlets,
          maxOutlets: inputs.pduOutlets,
          ports,
          issues,
          linkedIds,
        };
      }
    } else {
      for (const rack of result.racks) {
        const device = rack.devices.find((d) => d.id === selection.device);
        if (device) {
          const ports = portsForOwner(result.cables, device.id);
          const linkedIds = new Set<string>([device.id, ...ports.map((p) => p.peerId)]);
          const issues = result.issues.filter(
            (i) => i.target === device.id || (i.category === "redundancy" && i.target === rack.id),
          );
          return {
            kind: "device",
            rack,
            device,
            ports,
            missingLinks: missingDeviceLinks(inputs, device, ports),
            issues,
            linkedIds,
          };
        }
      }
    }
  }

  const rack = result.racks.find((r) => r.id === selection.rack) ?? result.racks[0];
  const issues = result.issues.filter(
    (i) =>
      i.target === rack.id ||
      i.target.startsWith(rack.id + "-PDU-") ||
      rack.devices.some((d) => d.id === i.target),
  );
  const cableCount = result.cables.filter(
    (c) => c.fromRack === rack.id || c.toRack === rack.id,
  ).length;
  return {
    kind: "rack",
    rack,
    issues,
    cableCount,
    linkedIds: new Set<string>(),
  };
}

export type CheckSummary = {
  category: Check;
  passed: boolean;
  issues: Issue[];
  used: number;
  allowance: number;
  maximum: number;
  ratio: number;
};

export function planSummary(inputs: Inputs, result: Plan) {
  const fraction = (100 - inputs.reservePct) / 100;
  const maxWatts = inputs.pduKW * 1000;
  const safeWatts = Math.floor(maxWatts * fraction);
  const safeOutlets = Math.floor(inputs.pduOutlets * fraction);
  const safePorts = Math.floor(inputSwitchPorts(inputs) * fraction);

  const totalWatts = result.racks.reduce((sum, r) => sum + r.watts, 0);
  const peakRackWatts = result.racks.reduce((max, r) => Math.max(max, r.watts), 0);
  const totalUsedU = result.racks.reduce((sum, r) => sum + r.usedU, 0);
  const totalCapacityU = inputs.rackCount * inputs.rackUnits;
  const totalReservedU = result.racks.reduce((sum, r) => sum + r.reservedU, 0);

  let dataCables = 0;
  let managementCables = 0;
  let powerCables = 0;
  let interRackCables = 0;
  for (const c of result.cables) {
    if (c.kind === "data") dataCables++;
    else if (c.kind === "management") managementCables++;
    else powerCables++;
    if (c.fromRack !== c.toRack) interRackCables++;
  }

  const issuesByRack = new Map<string, Issue[]>();
  const issuesByTarget = new Map<string, Issue[]>();
  for (const r of result.racks) issuesByRack.set(r.id, []);
  for (const item of result.issues) {
    if (item.target) {
      const list = issuesByTarget.get(item.target) ?? [];
      list.push(item);
      issuesByTarget.set(item.target, list);
      const sel = targetSelection(result, item.target);
      issuesByRack.get(sel.rack)?.push(item);
    }
  }

  // Compute peak utilization per check category for visual capacity bars (including gapU clearance envelope).
  const usableRackU = Math.max(1, inputs.rackUnits - (result.racks[0]?.reservedU ?? 0));
  const peakUsedU = result.racks.reduce((max, r) => {
    const switchEnvelope = inputs.rackUnits - r.reserveTopU;
    const serverTopU = r.devices.reduce(
      (top, d) => (isServer(d) ? Math.max(top, d.u + d.height - 1) : top),
      0,
    );
    return Math.max(max, r.usedU, switchEnvelope + serverTopU);
  }, 0);
  const spaceRatio =
    result.missing.length > 0 ? 1.05 : Math.min(1.2, peakUsedU / Math.max(1, usableRackU));

  const switchDemands = result.issues.filter((i) => i.category === "network").map((i) => i.count);
  let peakSwitchUsed = switchDemands.length ? Math.max(...switchDemands) : 0;
  if (!peakSwitchUsed) {
    for (const r of result.racks) {
      for (const d of r.devices) {
        if (d.kind === "data" || d.kind === "management") {
          const count = result.cables.filter((c) => c.to.startsWith(d.id + "/")).length;
          if (count > peakSwitchUsed) peakSwitchUsed = count;
        }
      }
    }
  }

  const peakFeedWatts = result.racks.reduce((max, r) => Math.max(max, ...r.feedWatts), 0);
  const peakFeedOutlets = result.racks.reduce((max, r) => Math.max(max, ...r.outlets), 0);
  const wattsRatio = safeWatts > 0 ? peakFeedWatts / safeWatts : peakFeedWatts > 0 ? 1.1 : 0;
  const outletsRatio =
    safeOutlets > 0 ? peakFeedOutlets / safeOutlets : peakFeedOutlets > 0 ? 1.1 : 0;

  const checks: Record<Check, CheckSummary> = {
    space: {
      category: "space",
      passed: !result.issues.some((i) => i.category === "space"),
      issues: result.issues.filter((i) => i.category === "space"),
      used: peakUsedU,
      allowance: usableRackU,
      maximum: inputs.rackUnits,
      ratio: spaceRatio,
    },
    network: {
      category: "network",
      passed: !result.issues.some((i) => i.category === "network"),
      issues: result.issues.filter((i) => i.category === "network"),
      used: peakSwitchUsed,
      allowance: safePorts,
      maximum: inputs.switchPorts,
      ratio: safePorts > 0 ? peakSwitchUsed / safePorts : peakSwitchUsed > 0 ? 1.1 : 0,
    },
    power: {
      category: "power",
      passed: !result.issues.some((i) => i.category === "power"),
      issues: result.issues.filter((i) => i.category === "power"),
      used: peakFeedWatts,
      allowance: safeWatts,
      maximum: maxWatts,
      ratio: Math.max(wattsRatio, outletsRatio),
    },
    redundancy: {
      category: "redundancy",
      passed: !result.issues.some((i) => i.category === "redundancy"),
      issues: result.issues.filter((i) => i.category === "redundancy"),
      used: inputs.feeds,
      allowance: inputs.dualPower ? 2 : 1,
      maximum: 2,
      ratio: inputs.dualPower && inputs.feeds < 2 ? 1.1 : 0.5,
    },
  };

  return {
    totalWatts,
    peakRackWatts,
    peakFeedWatts,
    peakFeedOutlets,
    safeWatts,
    maxWatts,
    safeOutlets,
    safePorts,
    totalUsedU,
    totalCapacityU,
    totalReservedU,
    dataCables,
    managementCables,
    powerCables,
    interRackCables,
    issuesByRack,
    issuesByTarget,
    checks,
  };
}

function inputSwitchPorts(inputs: Inputs) {
  return inputs.switchPorts;
}
