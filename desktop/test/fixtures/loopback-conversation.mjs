import assert from "node:assert/strict";
import { once } from "node:events";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";

const reply = "Studio ACP smoke OK.";
const model = "test-model";

export async function startLoopbackProvider({ config, dshHome, home, kernel }) {
  const requests = [];
  const server = http.createServer(async (req, res) => {
    if (req.url === "/v1/models") {
      res.setHeader("Content-Type", "application/json");
      res.end(JSON.stringify({ data: [{ id: model }] }));
      return;
    }
    if (req.url !== "/v1/chat/completions") {
      res.writeHead(404).end();
      return;
    }
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const payload = JSON.parse(Buffer.concat(chunks).toString());
    requests.push({ model: payload.model, messages: payload.messages });
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    const chunk = (delta, finish_reason) =>
      "data: " +
      JSON.stringify({
        id: "chatcmpl-smoke",
        model,
        object: "chat.completion.chunk",
        created: 1,
        choices: [{ index: 0, delta, finish_reason }],
      }) +
      "\n\n";
    res.end(
      chunk({ role: "assistant", content: reply }, null) + chunk({}, "stop") + "data: [DONE]\n\n",
    );
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const provider = {
    displayName: "Local smoke",
    apiKeyEnv: "TEXSYS_MOCK_PROVIDER_KEY",
    api: "openai-completions",
    baseURL: "http://127.0.0.1:" + server.address().port + "/v1",
    models: [{ id: model, name: "Test", contextWindow: 8192, maxTokens: 500 }],
  };
  fs.mkdirSync(dshHome, { recursive: true });
  fs.writeFileSync(
    path.join(dshHome, "settings.yaml"),
    JSON.stringify({
      "llm-pi-ai": { providers: { "local-smoke": provider } },
      "agent-default-model": { provider: "local-smoke", model },
    }),
  );
  fs.mkdirSync(path.dirname(config), { recursive: true });
  fs.writeFileSync(
    config,
    JSON.stringify({
      agents: {
        "deepseek-harness": {
          ...(kernel ? { command: [kernel, "--profile", "acp"] } : {}),
          env: {
            DSH_HOME: dshHome,
            HOME: home,
            TEXSYS_MOCK_PROVIDER_KEY: "loopback-test",
            NO_PROXY: "127.0.0.1,localhost",
          },
        },
      },
    }),
  );
  return {
    async verify(request) {
      const state = await request("agent.state");
      assert.equal(state.kernel.source, kernel ? "configured" : "managed");
      const { id } = await request("agent.create", {}, { mode: "ask" });
      let after = 0;
      const deadline = Date.now() + 55000;
      async function observe(predicate) {
        while (Date.now() < deadline) {
          const batch = await request("agent.events", {
            session: id,
            after: String(after),
            wait: "0.5",
          });
          after = batch.seq;
          assert.ok(
            !["error", "exited"].includes(batch.session.state),
            batch.session.error + "\n" + batch.session.stderr,
          );
          if (predicate(batch)) return;
        }
        throw new Error("Timed out waiting for the DSH conversation");
      }
      try {
        await observe((b) => b.session.state === "ready");
        await request("agent.prompt", {}, { session: id, text: "Reply with only " + reply });
        let output = "",
          finished = false;
        await observe((b) => {
          for (const event of b.events) {
            if (event.update?.sessionUpdate === "agent_message_chunk")
              output += event.update.content.text;
            if (event.type === "turn_end") {
              assert.equal(event.stopReason, "end_turn", event.error);
              finished = true;
            }
          }
          return finished && b.session.state === "ready";
        });
        assert.equal(output.trim(), reply);
        assert.ok(
          requests.some(
            (r) =>
              r.model === model && JSON.stringify(r.messages).includes("Reply with only " + reply),
          ),
        );
      } finally {
        await request("agent.close", {}, { session: id });
      }
    },
    async close() {
      server.closeAllConnections();
      await new Promise((resolve) => server.close(resolve));
    },
  };
}
