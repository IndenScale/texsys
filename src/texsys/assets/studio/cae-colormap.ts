import type { Point3 } from "./preview-viewport";

export type CaeFieldSpec = {
  id: string;
  label: string;
  unit: string;
  colormap: string;
  range: [number, number];
  limit_min?: number | null;
  limit_max?: number | null;
  transient?: boolean;
};

export type CaeBinding = {
  entity_id?: string;
  segment_id?: string;
  net_id?: string;
  source_ref?: string | null;
  route_ref?: string | null;
  severity?: string;
  values: Record<string, number | number[]>;
};

export type CaeDiagnosticRef = {
  rule_id?: string;
  severity?: string;
  message?: string;
  file?: string;
  span?: { line: number; column: number; end_line: number; end_column: number };
};

export type CaeOverlay = {
  schema_version: number;
  run_id: string;
  mode: string;
  digest?: string;
  timestamps_s: number[];
  fields: Record<string, CaeFieldSpec>;
  bindings: Record<string, CaeBinding>;
  diagnostics_by_prim?: Record<string, CaeDiagnosticRef[]>;
};

const COLORMAPS: Record<string, Point3[]> = {
  viridis: [
    [0.267, 0.005, 0.329],
    [0.283, 0.141, 0.458],
    [0.254, 0.265, 0.53],
    [0.164, 0.471, 0.558],
    [0.135, 0.659, 0.518],
    [0.478, 0.821, 0.318],
    [0.993, 0.906, 0.144],
  ],
  turbo: [
    [0.19, 0.072, 0.232],
    [0.253, 0.365, 0.848],
    [0.114, 0.692, 0.785],
    [0.371, 0.875, 0.415],
    [0.858, 0.826, 0.167],
    [0.979, 0.483, 0.123],
    [0.642, 0.092, 0.09],
  ],
  rdylgn_r: [
    [0.102, 0.596, 0.314],
    [0.4, 0.741, 0.388],
    [0.851, 0.937, 0.545],
    [0.996, 0.878, 0.545],
    [0.957, 0.427, 0.263],
    [0.843, 0.188, 0.153],
  ],
};

export function sampleColormap(name: string, ratio: number): Point3 {
  const stops = COLORMAPS[name] ?? COLORMAPS.viridis;
  const clamped = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0));
  const scaled = clamped * (stops.length - 1);
  const lo = Math.floor(scaled);
  const hi = Math.min(stops.length - 1, lo + 1);
  const frac = scaled - lo;
  const a = stops[lo];
  const b = stops[hi];
  return [a[0] + (b[0] - a[0]) * frac, a[1] + (b[1] - a[1]) * frac, a[2] + (b[2] - a[2]) * frac];
}

export function colormapGradientCss(name: string): string {
  const stops = COLORMAPS[name] ?? COLORMAPS.viridis;
  const cssStops = stops.map(([r, g, b], idx) => {
    const pct = Math.round((idx / (stops.length - 1)) * 100);
    return `rgb(${Math.round(r * 255)}, ${Math.round(g * 255)}, ${Math.round(b * 255)}) ${pct}%`;
  });
  return `linear-gradient(90deg, ${cssStops.join(", ")})`;
}

export function bindingScalarAt(
  binding: CaeBinding | undefined,
  fieldId: string,
  timeIndex: number,
): number | undefined {
  if (!binding) return undefined;
  const raw = binding.values[fieldId];
  if (typeof raw === "number" && Number.isFinite(raw)) return raw;
  if (Array.isArray(raw) && raw.length > 0) {
    const idx = Math.max(0, Math.min(raw.length - 1, timeIndex));
    const val = raw[idx];
    return typeof val === "number" && Number.isFinite(val) ? val : undefined;
  }
  return undefined;
}
