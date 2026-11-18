import os from "node:os";
import path from "node:path";

function xdg(env, variable, fallback) {
  return path.isAbsolute(env[variable] || "") ? env[variable] : path.join(os.homedir(), fallback);
}

export function privatePaths(env = process.env) {
  const config = path.join(xdg(env, "XDG_CONFIG_HOME", ".config"), "texsys");
  const files = ["studio-ai.json", "studio-agents.json", "config.toml"].map((name) =>
    path.join(config, name),
  );
  const trees = [
    path.resolve(env.DSH_HOME || path.join(os.homedir(), ".dsh")),
    path.join(xdg(env, "XDG_STATE_HOME", ".local/state"), "texsys/agent-sessions"),
    path.join(xdg(env, "XDG_CACHE_HOME", ".cache"), "texsys/dsh-patches"),
  ];
  files.push(path.join(trees[0], ".env"), path.join(trees[0], ".credentials.yaml"));
  return { files, trees };
}
