import fs from "node:fs";
import path from "node:path";
import { atomicWrite, object } from "./common.mjs";

export const validId = (id) => typeof id === "string" && /^[0-9a-f]{32}$/.test(id);
export const persisted = new Set([
  "configured",
  "mode",
  "user",
  "update",
  "fs",
  "terminal",
  "permission",
  "permission_resolved",
  "turn_end",
]);
const maxBytes = 16 * 1024 * 1024;

// A single main process services every window. Read/modify/write synchronously so
// two workspace sessions cannot publish snapshots of the same stale history index.
export class History {
  constructor(directory) {
    this.directory = directory;
    this.diagnostics = [];
  }
  entries() {
    try {
      const data = JSON.parse(fs.readFileSync(path.join(this.directory, "index.json"), "utf8"));
      return Object.fromEntries(
        Object.entries(data.sessions ?? {}).filter(
          ([id, item]) => validId(id) && object(item) && item.id === id,
        ),
      );
    } catch (error) {
      if (error.code !== "ENOENT") this.diagnostics = ["无法读取会话历史索引。"];
      return {};
    }
  }
  set(entry) {
    try {
      const sessions = this.entries();
      sessions[entry.id] = entry;
      atomicWrite(
        path.join(this.directory, "index.json"),
        JSON.stringify({ version: 1, sessions }, null, 1) + "\n",
      );
    } catch {
      this.diagnostics = ["无法保存会话历史。"];
    }
  }
  append(id, event) {
    try {
      const file = path.join(this.directory, id + ".jsonl");
      const size = fs.statSync(file, { throwIfNoEntry: false })?.size ?? 0;
      const line = JSON.stringify(event) + "\n";
      if (size + Buffer.byteLength(line) <= maxBytes)
        fs.appendFileSync(file, line, { mode: 0o600 });
    } catch {
      this.diagnostics = ["无法保存会话历史。"];
    }
  }
  events(id) {
    try {
      const file = path.join(this.directory, id + ".jsonl");
      if (fs.statSync(file).size > maxBytes) throw new Error();
      return fs
        .readFileSync(file, "utf8")
        .split("\n")
        .flatMap((line) => {
          try {
            const event = JSON.parse(line);
            return persisted.has(event?.type) ? [event] : [];
          } catch {
            return [];
          }
        });
    } catch {
      return [];
    }
  }
  remove(id) {
    const sessions = this.entries();
    delete sessions[id];
    atomicWrite(
      path.join(this.directory, "index.json"),
      JSON.stringify({ version: 1, sessions }, null, 1) + "\n",
    );
    fs.rmSync(path.join(this.directory, id + ".jsonl"), { force: true });
  }
}
