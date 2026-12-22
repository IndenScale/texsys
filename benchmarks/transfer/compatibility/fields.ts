/** Compare the relationship fields using a decoder independent of libyaml. */
const documents: string[] = await Bun.stdin.json();
function subset(raw: string) {
  try {
    const d = Bun.YAML.parse(raw) as Record<string, unknown>;
    const fields = ["name", "slug", "manufacturer", "model", "module_bay_types"];
    const copy: Record<string, unknown> = Object.fromEntries(
      fields.filter((k) => Object.hasOwn(d, k)).map((k) => [k, d[k]]),
    );
    if (Object.hasOwn(d, "module-bays")) {
      copy["module-bays"] = (d["module-bays"] as Record<string, unknown>[]).map((v) =>
        Object.fromEntries(
          ["name", "position", "module_bay_types"]
            .filter((k) => Object.hasOwn(v, k))
            .map((k) => [k, v[k]]),
        ),
      );
    }
    return copy;
  } catch {
    return null;
  }
}
console.log(JSON.stringify(documents.map(subset)));
