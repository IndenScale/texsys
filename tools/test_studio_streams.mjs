import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import esbuild from "esbuild-wasm";

const source = new URL("../src/texsys/assets/studio/studio-streams.ts", import.meta.url);
const { code } = esbuild.transformSync(await readFile(source, "utf8"), { loader: "ts" });
const { webStudioStreams } = await import(
  `data:text/javascript;base64,${Buffer.from(code).toString("base64")}`
);

test("the Web terminal translates the host stream into authenticated, bounded PTY frames", (t) => {
  let token;
  class MockSocket {
    static instance;
    static OPEN = 1;
    readyState = 0;
    sent = [];
    bufferedAmount = 0;
    constructor(url, protocols) {
      MockSocket.instance = this;
      assert.equal(String(url), "wss://localhost:8710/api/terminal/ws");
      assert.deepEqual(protocols, ["texsys-terminal-v1", "session-token"]);
    }
    send(data) {
      this.sent.push(typeof data === "string" ? JSON.parse(data) : data);
    }
    close() {
      this.readyState = 3;
    }
    receive(message) {
      this.onmessage({
        data:
          typeof message === "object" && !(message instanceof ArrayBuffer)
            ? JSON.stringify(message)
            : message,
      });
    }
  }
  const priorSocket = globalThis.WebSocket;
  globalThis.WebSocket = MockSocket;
  const priorWindow = globalThis.window;
  const priorDocument = globalThis.document;
  globalThis.window = { location: { href: "https://localhost:8710/" } };
  globalThis.document = { querySelector: () => (token ? { content: token } : null) };
  t.after(() => {
    globalThis.WebSocket = priorSocket;
    if (priorWindow) globalThis.window = priorWindow;
    else delete globalThis.window;
    if (priorDocument) globalThis.document = priorDocument;
    else delete globalThis.document;
  });
  const start = { shell: "bash", command: "pwd", cwd: "repository", rows: 23, cols: 80 };
  const info = { pid: 42, shell: "bash", commandLine: "bash -i" };
  const received = [];
  let acknowledge;
  const events = {
    ready: (value) => received.push(value),
    data: (bytes, ack) => {
      received.push(Array.from(bytes));
      acknowledge = ack;
    },
    exit: (code) => received.push(code),
    error: (message) => received.push(message),
    disconnected: () => received.push("disconnected"),
  };
  assert.equal(webStudioStreams.openTerminal(start, events), undefined);
  assert.equal(MockSocket.instance, undefined);
  token = "session-token";
  const channel = webStudioStreams.openTerminal(start, events);
  const socket = MockSocket.instance;
  socket.readyState = MockSocket.OPEN;
  socket.onopen();
  assert.deepEqual(socket.sent.shift(), { type: "start", ...start });
  socket.receive({ type: "ready", ...info });
  channel.resize(100, 30);
  assert.deepEqual(socket.sent.shift(), { type: "resize", cols: 100, rows: 30 });
  assert.equal(channel.write(new Uint8Array(16385)), true);
  assert.deepEqual(
    socket.sent.splice(0).map((bytes) => bytes.length),
    [16384, 1],
  );
  socket.bufferedAmount = 131072;
  assert.equal(channel.write(Uint8Array.of(1)), false);
  socket.receive(Uint8Array.of(65, 66).buffer);
  assert.deepEqual(socket.sent, []);
  acknowledge();
  acknowledge();
  assert.deepEqual(socket.sent.splice(0), [{ type: "ack", bytes: 2 }]);
  socket.receive({ type: "error", message: "unavailable" });
  socket.receive({ type: "exit", code: 5 });
  socket.onclose();
  assert.deepEqual(received, [info, [65, 66], "unavailable", 5, "disconnected"]);
  socket.receive(Uint8Array.of(67).buffer);
  channel.close();
  acknowledge();
  assert.deepEqual(socket.sent, [{ type: "close" }]);
  assert.equal(socket.onmessage, null);
});
