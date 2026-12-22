// A second reader for top-level scalar declarations. No imports from source packages.
const columns: string[] = JSON.parse(Bun.argv[2]);
const items: string[] = await Bun.stdin.json();
const results = items.map((raw) => {
  try {
    const record = Bun.YAML.parse(raw) as Record<string, unknown>;
    if (!record || Array.isArray(record) || typeof record !== "object") return null;
    const selected: Record<string, unknown> = Object.create(null);
    for (const k of columns) {
      if (!Object.hasOwn(record, k)) continue;
      const value = record[k];
      if (!(
        typeof value === "string" ||
        typeof value === "boolean" ||
        (typeof value === "number" && Number.isFinite(value))
      ))
        return null;
      selected[k] = value;
    }
    return selected;
  } catch {
    return null;
  }
});
process.stdout.write(JSON.stringify(results));
