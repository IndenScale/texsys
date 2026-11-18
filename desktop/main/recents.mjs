import fs from "node:fs";
import { createHash, randomUUID } from "node:crypto";
import path from "node:path";

export function fileId(file) {
  return createHash("sha256").update(file).digest("hex");
}
export function atomicUserFile(file, bytes) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const tmp = path.join(path.dirname(file), ".tex-studio-" + randomUUID());
  try {
    fs.writeFileSync(tmp, bytes, { mode: 0o600, flag: "wx" });
    fs.renameSync(tmp, file);
  } finally {
    fs.rmSync(tmp, { force: true });
  }
}
export class Recents {
  constructor(directory) {
    this.file = path.join(directory, "recent.json");
  }
  entries() {
    try {
      return JSON.parse(fs.readFileSync(this.file, "utf8"))
        .filter(
          (item) =>
            item &&
            typeof item.path === "string" &&
            path.isAbsolute(item.path) &&
            (item.kind === "directory" || item.kind === "file") &&
            item.id === fileId(item.path),
        )
        .slice(0, 24);
    } catch (error) {
      if (error.code === "ENOENT") return [];
      throw error;
    }
  }
  view() {
    return this.entries().map(({ id, path: file, kind }) => ({
      id,
      handle: { id, kind, name: path.basename(file) || file },
    }));
  }
  remember(file, kind) {
    const id = fileId(file);
    atomicUserFile(
      this.file,
      JSON.stringify(
        [{ id, path: file, kind }, ...this.entries().filter((item) => item.id !== id)].slice(0, 24),
      ),
    );
    return this.view();
  }
  forget(id) {
    atomicUserFile(this.file, JSON.stringify(this.entries().filter((item) => item.id !== id)));
    return this.view();
  }
}
