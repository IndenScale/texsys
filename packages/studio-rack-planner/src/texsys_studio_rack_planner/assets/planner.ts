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
const isServer = (d: Device) => d.kind === "server1" || d.kind === "server2";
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
