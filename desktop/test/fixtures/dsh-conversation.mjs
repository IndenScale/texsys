// This process receives a fresh HOME, DSH_HOME and a minimal environment.
import fs from "node:fs";
import path from "node:path";
import { managedRuntime } from "../../main/agent/common.mjs";
import { createAgentService } from "../../main/agent/index.mjs";
import { startLoopbackProvider } from "./loopback-conversation.mjs";

const home = process.env.HOME;
const root = path.join(home, "workspace");
fs.mkdirSync(root, { recursive: true });
const config = path.join(home, "studio-agents.json");
const provider = await startLoopbackProvider({
  config,
  home,
  dshHome: process.env.DSH_HOME,
  kernel: managedRuntime() ? undefined : process.argv[2],
});
const service = createAgentService({ root, config, windowId: 1 });
try {
  await provider.verify(service.request);
  console.log(
    "DSH ACP ready, read-only preset attested, and streamed local provider reply verified.",
  );
} finally {
  await service.close();
  await provider.close();
}
