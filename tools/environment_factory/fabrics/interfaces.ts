// An independent safe parser of the interface projections. Neither extension nor manufacturer dispatches a reader.
const docs: string[] = await Bun.stdin.json();
const fields = ["name", "type", "mgmt_only", "enabled", "bridge", "speed", "duplex", "mgmt-only"];
function project(raw: string) {
  try {
    const x = Bun.YAML.parse(raw) as Record<string, unknown>;
    if (!x || !Array.isArray(x.interfaces)) return null;
    return {
      manufacturer: x.manufacturer,
      model: x.model,
      interfaces: x.interfaces.map((item) => {
        if (!item || typeof item !== "object" || Array.isArray(item)) return null;
        return Object.fromEntries(
          fields.filter((k) => Object.hasOwn(item, k)).map((k) => [k, item[k]]),
        );
      }),
    };
  } catch {
    return null;
  }
}
console.log(JSON.stringify(docs.map(project)));
