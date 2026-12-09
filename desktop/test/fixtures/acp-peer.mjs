// Deterministic subprocess for Studio's ACP contract tests; no provider or network access.
import { createInterface } from "node:readline";
import path from "node:path";
const send = (msg) => process.stdout.write(JSON.stringify({ jsonrpc: "2.0", ...msg }) + "\n");
let seq = 1000,
  cancel;
const pending = new Map();
const call = (method, params) =>
  new Promise((resolve) => {
    const id = ++seq;
    pending.set(id, resolve);
    send({ id, method, params: { sessionId: "kernel-1", ...params } });
  });
const update = (event) =>
  send({ method: "session/update", params: { sessionId: "kernel-1", update: event } });
async function handle(method, p) {
  switch (method) {
    case "initialize":
      return {
        protocolVersion: 1,
        agentInfo: { title: "Scripted DSH", version: "test" },
        agentCapabilities: {
          sessionCapabilities: process.env.NO_RESUME ? { close: {} } : { close: {}, resume: {} },
          promptCapabilities: { image: true },
        },
      };
    case "session/new":
    case "session/resume": {
      const preset = process.env.TEXSYS_SESSION_PERMISSION;
      if (preset) process.stderr.write(`texsys-permission-ready kernel-1 ${preset} 10 1000\n`);
      return { sessionId: "kernel-1", configOptions: [{ id: "model", currentValue: "mock" }] };
    }
    case "session/set_config_option":
      return { configOptions: [{ id: p.configId, currentValue: p.value }] };
    case "session/prompt": {
      const text = p.prompt[0].text;
      if (text === "crash") process.exit(3);
      if (text === "echo context") {
        update({
          sessionUpdate: "agent_message_chunk",
          content: { type: "text", text: JSON.stringify(p.prompt) },
        });
        return { stopReason: "end_turn" };
      }
      if (text === "wait") await new Promise((resolve) => (cancel = resolve));
      if (text === "tools") {
        const file = path.join(process.cwd(), "notes.txt");
        const read = await call("fs/read_text_file", { path: file, line: 2, limit: 1 });
        const outside = await call("fs/read_text_file", {
          path: path.join(process.cwd(), "escape-file"),
        });
        const permit = await call("session/request_permission", {
          options: [{ optionId: "allow", kind: "allow_once" }],
          toolCall: { title: "Write test workspace" },
        });
        const written = await call("fs/write_text_file", {
          path: path.join(process.cwd(), "child/new.txt"),
          content: "saved",
        });
        const terminal = await call("terminal/create", {
          command: process.execPath,
          args: ["-e", "console.log('terminal-ok')"],
          ...(process.versions.electron
            ? { env: [{ name: "ELECTRON_RUN_AS_NODE", value: "1" }] }
            : {}),
        });
        let output;
        if (terminal.result) {
          const terminalId = terminal.result.terminalId;
          await call("terminal/wait_for_exit", { terminalId });
          output = (await call("terminal/output", { terminalId })).result;
          await call("terminal/release", { terminalId });
        }
        update({
          sessionUpdate: "agent_message_chunk",
          content: {
            type: "text",
            text: JSON.stringify({
              read: read.result,
              outside: outside.error,
              permission: permit.result,
              written: written.error,
              terminal: terminal.error,
              output,
            }),
          },
        });
      } else if (text === "track goal") {
        update({ sessionUpdate: "tool_call", toolCallId: "g", title: "create_goal" });
        update({
          sessionUpdate: "tool_call_update",
          toolCallId: "g",
          status: "completed",
          content: [
            {
              type: "content",
              content: {
                type: "text",
                text: JSON.stringify({ goal: { phase: "active" }, activation: "armed" }),
              },
            },
          ],
        });
      } else {
        update({
          sessionUpdate: "agent_message_chunk",
          content: { type: "text", text: "received " + p.prompt.map((b) => b.type).join(",") },
        });
      }
      return { stopReason: text === "wait" ? "cancelled" : "end_turn" };
    }
    case "session/cancel":
      cancel?.();
      return {};
    case "session/close":
      cancel?.();
      return {};
    default:
      throw new Error("Unsupported method");
  }
}
createInterface({ input: process.stdin }).on("line", (line) => {
  const m = JSON.parse(line);
  if (!m.method) {
    pending.get(m.id)?.(m);
    pending.delete(m.id);
    return;
  }
  void handle(m.method, m.params).then(
    (result) => {
      if (m.id !== undefined) send({ id: m.id, result });
    },
    (error) => send({ id: m.id, error: { code: -32602, message: error.message } }),
  );
});
