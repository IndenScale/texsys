// Apply Studio's selected preset to the root Agent, including seeded resumes.
export const name = "texsys-session-permission";
export const inject = ["agents", "permissionPresets"];

export function apply(ctx) {
  ctx.on("agent/created", ({ agent }) => {
    if (!ctx.agents.roots().includes(agent)) return;
    const preset = process.env.TEXSYS_SESSION_PERMISSION;
    ctx.permissionPresets.set(agent.session, preset);
    if (ctx.permissionPresets.current(agent.session) !== preset) {
      throw new Error("Tex Studio could not apply the requested session permission");
    }
    const size = agent.session.requestContext()?.contextWindow;
    const meter = ctx.get("tokenMeter");
    const used = size > 0 && meter ? meter.measure(agent.session).totalTokens : undefined;
    const usage =
      Number.isSafeInteger(used) && Number.isSafeInteger(size) ? ` ${used} ${size}` : "";
    process.stderr.write(`texsys-permission-ready ${agent.id} ${preset}${usage}\n`);
  });
}
