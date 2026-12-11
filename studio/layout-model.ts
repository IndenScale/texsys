/** Layout source model shared by the layout editor (spec/sdl/05-layout-source.md). */

export type LayoutState = "fixed" | "partial" | "unplaced";
export type Freedom = "x" | "y" | "z" | "rotation";
export type Ownership = { generator: string; files: string[]; inputs: string };
export type Placement = {
  state: LayoutState;
  position?: [number, number, number];
  rotation_deg?: number;
  relative_to?: string;
  free?: Freedom[];
  origin?: Ownership;
  detached_from?: Ownership;
};
export type LayoutDocument = {
  schema_version: 1;
  component: string;
  frame: { reference: string; units: "m"; up_axis: "Z" };
  placements: Record<string, Placement>;
};
export type Pose = { x: number; y: number; z: number; rotation: number };
export type LayoutOwnership = "manual" | "generated" | "detached";
export const LAYOUT_DEFINITION_DRAG = "application/x-texsys-definition";
export const LAYOUT_OCCURRENCE_DRAG = "application/x-texsys-occurrence";

export function isLayoutPath(path: string) {
  return /\.placement\.json$/i.test(path);
}

const finite = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

/** Parse a layout source; return an error message for anything the editor cannot represent. */
export function parseLayout(content: string): { document?: LayoutDocument; error?: string } {
  let data: unknown;
  try {
    data = JSON.parse(content);
  } catch (error) {
    return { error: String(error instanceof Error ? error.message : error) };
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) return { error: "layout" };
  const document = data as LayoutDocument;
  if (
    document.schema_version !== 1 ||
    typeof document.component !== "string" ||
    !document.frame ||
    typeof document.frame !== "object" ||
    typeof document.frame.reference !== "string" ||
    document.frame.units !== "m" ||
    document.frame.up_axis !== "Z" ||
    !document.placements ||
    typeof document.placements !== "object" ||
    Array.isArray(document.placements)
  )
    return { error: "layout" };
  for (const placement of Object.values(document.placements)) {
    if (!placement || typeof placement !== "object") return { error: "layout" };
    if (
      !["fixed", "partial", "unplaced"].includes(placement.state) ||
      (placement.rotation_deg !== undefined && !finite(placement.rotation_deg)) ||
      (placement.free !== undefined && !Array.isArray(placement.free)) ||
      (placement.relative_to !== undefined && typeof placement.relative_to !== "string")
    )
      return { error: "layout" };
    if (
      placement.state !== "unplaced" &&
      (!Array.isArray(placement.position) ||
        placement.position.length !== 3 ||
        !placement.position.every(finite))
    )
      return { error: "layout" };
  }
  return { document };
}

function sortValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortValue);
  if (value && typeof value === "object")
    return Object.fromEntries(
      Object.keys(value)
        .sort()
        .map((key) => [key, sortValue((value as Record<string, unknown>)[key])]),
    );
  return value;
}

/** Same canonical form as `texsys format`: sorted keys, two-space indent, final newline. */
export function serializeLayout(document: LayoutDocument) {
  return JSON.stringify(sortValue(document), null, 2) + "\n";
}

export function ownership(placement: Placement): LayoutOwnership {
  return placement.origin ? "generated" : placement.detached_from ? "detached" : "manual";
}

/** Resolve placed records into the layout root frame, mirroring texsys.layouts.resolve_poses. */
export function resolvePoses(document: LayoutDocument): Map<string, Pose> {
  const resolved = new Map<string, Pose>();
  const placements = document.placements;
  const visit = (name: string, trail: Set<string>): Pose | undefined => {
    const known = resolved.get(name);
    if (known) return known;
    const record = placements[name];
    if (!record || record.state === "unplaced" || !record.position || trail.has(name)) return;
    let [x, y, z] = record.position;
    let rotation = record.rotation_deg ?? 0;
    if (record.relative_to) {
      const parent = visit(record.relative_to, new Set([...trail, name]));
      if (!parent) return;
      const angle = (parent.rotation * Math.PI) / 180;
      [x, y] = [
        parent.x + x * Math.cos(angle) - y * Math.sin(angle),
        parent.y + x * Math.sin(angle) + y * Math.cos(angle),
      ];
      z += parent.z;
      rotation += parent.rotation;
    }
    const pose = { x, y, z, rotation: ((rotation % 360) + 360) % 360 };
    resolved.set(name, pose);
    return pose;
  };
  for (const name of Object.keys(placements)) visit(name, new Set());
  return resolved;
}

export const snap = (value: number, step = 0.001) =>
  Number((Math.round(value / step) * step).toFixed(6)) || 0;

function clone(document: LayoutDocument): LayoutDocument {
  return JSON.parse(JSON.stringify(document)) as LayoutDocument;
}

/** Taking over a generated record is explicit: origin becomes detached_from. */
function takeOver(placement: Placement): Placement {
  if (!placement.origin) return placement;
  const { origin, ...rest } = placement;
  return { ...rest, detached_from: origin };
}

/** Move an instance so that its resolved pose lands on (x, y); keeps relative references. */
export function moveTo(document: LayoutDocument, name: string, x: number, y: number) {
  const next = clone(document);
  const current = next.placements[name];
  if (!current || current.state === "unplaced" || !current.position) return document;
  const poses = resolvePoses(next);
  const parent = current.relative_to ? poses.get(current.relative_to) : undefined;
  let local: [number, number] = [x, y];
  if (parent) {
    const angle = (-parent.rotation * Math.PI) / 180;
    const dx = x - parent.x,
      dy = y - parent.y;
    local = [
      dx * Math.cos(angle) - dy * Math.sin(angle),
      dx * Math.sin(angle) + dy * Math.cos(angle),
    ];
  }
  next.placements[name] = {
    ...takeOver(current),
    position: [snap(local[0]), snap(local[1]), current.position[2]],
  };
  return next;
}

export function updatePlacement(
  document: LayoutDocument,
  name: string,
  change: Partial<Placement>,
) {
  const next = clone(document);
  const current = next.placements[name] ?? { state: "unplaced" };
  const merged: Placement = { ...takeOver(current), ...change };
  if (merged.state === "unplaced") {
    delete merged.position;
    delete merged.rotation_deg;
    delete merged.relative_to;
    delete merged.free;
  } else {
    merged.position ??= [0, 0, 0];
    if (merged.state !== "partial") delete merged.free;
    else if (!merged.free?.length) merged.free = ["x", "y"];
    if (merged.rotation_deg === 0) delete merged.rotation_deg;
  }
  next.placements[name] = merged;
  return next;
}

export function placeAt(document: LayoutDocument, name: string, x: number, y: number) {
  const next = clone(document);
  const current = next.placements[name];
  const base = current ? takeOver(current) : {};
  next.placements[name] = {
    ...base,
    state: "fixed",
    position: [snap(x), snap(y), current?.position?.[2] ?? 0],
  };
  delete next.placements[name].free;
  delete next.placements[name].relative_to;
  return next;
}

export function detach(document: LayoutDocument, name: string) {
  const next = clone(document);
  if (next.placements[name]) next.placements[name] = takeOver(next.placements[name]);
  return next;
}

export function removePlacement(document: LayoutDocument, name: string) {
  const next = clone(document);
  delete next.placements[name];
  return next;
}

/** Map `system.sdl.json#Room` in a layout to the design index key `src/system.sdl.json#Room`. */
export function layoutComponentKey(document: LayoutDocument, layoutPath: string) {
  const [file, name] = document.component.split("#");
  const source = layoutPath.split("/")[0];
  return `${source}/${file}#${name}`;
}
