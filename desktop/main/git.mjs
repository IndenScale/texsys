import { spawn } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { conflict, inside, MAX_TEXT, readFile, sha, workspacePath } from "./files.mjs";

import { sharedAssets } from "./paths.mjs";

const MAX_CHANGES = 10000;
const MAX_DIFF = 16 * 1024 * 1024;
const DRAFT_LIMIT = 48 * 1024;
const policy = JSON.parse(
  await fs.readFile(path.join(sharedAssets, "distribution-policy.json"), "utf8"),
);
const locks = new Map();

function git(
  cwd,
  args,
  { accepted = [0], limit = 32 * 1024 * 1024, truncate = false, indexFile } = {},
) {
  return new Promise((resolve, reject) => {
    const env = { ...process.env, GIT_OPTIONAL_LOCKS: "0", GIT_TERMINAL_PROMPT: "0", LC_ALL: "C" };
    if (indexFile) env.GIT_INDEX_FILE = indexFile;
    const child = spawn(
      "git",
      ["--literal-pathspecs", "-c", "diff.relative=false", "-C", cwd, ...args],
      { env, stdio: ["ignore", "pipe", "pipe"] },
    );
    const chunks = [];
    let bytes = 0,
      errorText = "",
      timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGKILL");
    }, 20000);
    child.stdout.on("data", (data) => {
      const available = limit + 1 - bytes;
      if (available > 0) chunks.push(data.subarray(0, available));
      bytes += data.length;
    });
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", (text) => {
      errorText = (errorText + text).slice(-2000);
    });
    child.once("error", (error) => {
      clearTimeout(timer);
      reject(error);
    });
    child.once("close", (code) => {
      clearTimeout(timer);
      if (timedOut) reject(new Error("Git 操作超时。"));
      else if (!accepted.includes(code)) reject(new Error(errorText.trim() || "Git 操作失败。"));
      else if (bytes > limit && !truncate)
        reject(new Error("Git 输出超过上限，请缩小项目范围或在终端处理。"));
      else resolve(Buffer.concat(chunks));
    });
  });
}
async function text(root, args, options) {
  return (await git(root, args, options)).toString("utf8").trimEnd();
}
const headOf = (root) => text(root, ["rev-parse", "--verify", "HEAD"], { accepted: [0, 128] });
const branchOf = (root, short) =>
  text(root, ["symbolic-ref", "--quiet", ...(short ? ["--short"] : []), "HEAD"], {
    accepted: [0, 1],
  });
export async function getRepoRoot(root) {
  try {
    return await fs.realpath(await text(root, ["rev-parse", "--show-toplevel"]));
  } catch (error) {
    if (error.message.includes("not a git repository")) return null;
    throw error;
  }
}

export async function cloneRepository(rawUrl, parentDir) {
  const url = typeof rawUrl === "string" ? rawUrl.trim() : "";
  if (!url || url.startsWith("-") || /[\r\n\0]/.test(url)) {
    throw new Error("请输入有效的 Git 仓库 URL。");
  }
  const cleanUrl = url.replace(/[\\/]+$/, "");
  const lastSegment = cleanUrl.split(/[/:]/).pop() || "repository";
  const repoName = lastSegment.replace(/\.git$/i, "").replace(/[^\w.-]+/g, "-") || "repository";
  const targetDir = path.join(parentDir, repoName);
  const existing = await fs.stat(targetDir).catch(() => null);
  if (existing) {
    throw new Error(`目标目录已存在：${repoName}`);
  }
  await new Promise((resolve, reject) => {
    const env = { ...process.env, GIT_TERMINAL_PROMPT: "0", LC_ALL: "C" };
    const child = spawn("git", ["clone", "--", url, targetDir], {
      cwd: parentDir,
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let errorText = "";
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGKILL");
    }, 120000);
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", (chunk) => {
      errorText = (errorText + chunk).slice(-2000);
    });
    child.once("error", (error) => {
      clearTimeout(timer);
      reject(error);
    });
    child.once("close", (code) => {
      clearTimeout(timer);
      if (timedOut) reject(new Error("Git 克隆超时，请检查网络连接或在终端执行。"));
      else if (code !== 0) reject(new Error(errorText.trim() || "Git 克隆失败。"));
      else resolve();
    });
  });
  return { path: targetDir, name: repoName };
}

async function indexContents(root) {
  const filename = path.resolve(root, await text(root, ["rev-parse", "--git-path", "index"]));
  return fs.readFile(filename).catch((error) => {
    if (error.code === "ENOENT") return null;
    throw error;
  });
}

async function statusOf(root, build) {
  const repo = await getRepoRoot(root);
  if (!repo)
    return {
      status: { available: false, reason: "当前项目尚未使用 Git。", entries: [], snapshot: "" },
    };
  const [raw, head, branch, index] = await Promise.all([
    git(root, ["status", "--porcelain=v1", "-z", "--untracked-files=all", "--", "."]),
    headOf(root),
    branchOf(root, true),
    indexContents(root),
  ]);
  const parts = raw.toString("utf8").split("\0");
  const entries = [],
    signature = [];
  for (let i = 0; i < parts.length && parts[i]; i++) {
    const item = parts[i];
    const [index, worktree] = item.slice(0, 2);
    const absolute = path.resolve(repo, item.slice(3));
    const originalName = /[RC]/.test(item.slice(0, 2)) ? parts[++i] : null;
    if (
      !inside(root, absolute) ||
      (originalName && !inside(root, path.resolve(repo, originalName)))
    )
      continue;
    const relative = path.relative(root, absolute);
    try {
      const original = originalName ? path.relative(root, path.resolve(repo, originalName)) : null;
      if (original) await workspacePath({ root, build }, original, { missing: true });
      const file = await workspacePath({ root, build }, relative, { missing: true });
      const stat = await fs.lstat(file, { bigint: true }).catch((error) => {
        if (error.code === "ENOENT") return null;
        throw error;
      });
      if (stat && !stat.isFile()) continue;
      const digest = stat && stat.size <= MAX_TEXT ? sha(await fs.readFile(file)) : null;
      entries.push({ path: relative, index, worktree, original });
      signature.push([
        relative,
        index,
        worktree,
        original,
        stat?.mtimeNs.toString(),
        stat?.size.toString(),
        digest,
      ]);
    } catch {
      /* An inaccessible or private path cannot be changed through Studio. */
    }
  }
  const indexDigest = index ? sha(index) : "";
  const snapshot = sha(JSON.stringify([root, head, branch, indexDigest, signature]));
  return {
    head,
    indexDigest,
    status: {
      available: true,
      repository: repo,
      scope: path.relative(repo, root) || ".",
      branch: branch || head.slice(0, 8),
      detached: !branch,
      head,
      entries: entries.slice(0, MAX_CHANGES),
      truncated: entries.length > MAX_CHANGES,
      snapshot,
    },
  };
}
function validate(status, snapshot) {
  if (!status.available) throw new Error("当前项目没有 Git 仓库。");
  if (status.snapshot !== snapshot) throw conflict("Git 变更已更新，请刷新后再操作。");
}
export async function verifySourceSnapshot(root, build, snapshot) {
  validate((await statusOf(root, build)).status, snapshot);
}
const unresolved = (entry) =>
  [entry.index, entry.worktree].includes("U") ||
  ["AA", "DD"].includes(entry.index + entry.worktree);
function rejectPrivate(names) {
  for (const name of names) {
    const parts = name.toLowerCase().split("/");
    const file = parts.at(-1);
    let reason;
    if (
      parts.includes(".ssh") ||
      policy.CREDENTIAL_NAMES.includes(file) ||
      policy.CREDENTIAL_EXTENSIONS.includes(path.extname(file)) ||
      (file.startsWith(".env.") && file !== ".env.example")
    )
      reason = "本机凭证或配置文件";
    else if (parts.includes("refs") || policy.REFERENCE_EXTENSIONS.includes(path.extname(file)))
      reason = "原始参考资料";
    if (reason) throw new Error(reason + "禁止提交或发送：" + name);
  }
}
async function stagedPaths(root, build, status, base, indexFile) {
  const options = { indexFile };
  const prefix = ["diff", "--cached", "--no-renames", "--name-only", "-z"];
  const names = (
    await git(root, [...prefix, ...(base ? ["--ignore-submodules=dirty", base] : [])], options)
  )
    .toString()
    .split("\0")
    .filter(Boolean);
  if (!names.length) throw new Error("请先暂存需要提交的文件。");
  rejectPrivate(
    indexFile
      ? names
      : (await git(root, [...prefix, "--diff-filter=ACMRT"]))
          .toString()
          .split("\0")
          .filter(Boolean),
  );
  const visible = new Set(
    status.entries
      .filter((entry) => ![" ", "?"].includes(entry.index))
      .flatMap((entry) => [entry.path, entry.original]),
  );
  for (const name of names) {
    const absolute = path.resolve(status.repository, name);
    if (!inside(root, absolute))
      throw new Error("仓库中还有当前项目以外的暂存变更；请先处理这些变更，再提交当前项目。");
    const relative = path.relative(root, absolute);
    await workspacePath({ root, build }, relative, { missing: true });
    if (!visible.has(relative)) throw new Error("暂存区包含当前列表未显示的变更，请先在终端处理。");
  }
  if (status.entries.some(unresolved)) throw new Error("请先解决合并冲突。");
}
export async function stagedCommitDiff(root, build, snapshot) {
  const { status, head, indexDigest } = await statusOf(root, build);
  validate(status, snapshot);
  if (!indexDigest) throw new Error("请先暂存需要提交的文件。");
  const index = await indexContents(root);
  if (!index || sha(index) !== indexDigest) throw conflict("Git 变更已更新，请刷新后再操作。");
  const base = head || (await text(root, ["hash-object", "-t", "tree", os.devNull]));
  const temporary = await fs.mkdtemp(path.join(os.tmpdir(), "texsys-git-"));
  try {
    const indexFile = path.join(temporary, "index");
    await fs.writeFile(indexFile, index, { mode: 0o600 });
    await stagedPaths(root, build, status, base, indexFile);
    const patch = await git(
      root,
      [
        "diff",
        "--cached",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        "--submodule=short",
        "--ignore-submodules=dirty",
        "--unified=0",
        "--inter-hunk-context=0",
        base,
        "--",
        ".",
      ],
      { indexFile, limit: DRAFT_LIMIT, truncate: true },
    );
    await verifySourceSnapshot(root, build, snapshot);
    if (!patch.length || patch.includes(0)) throw new Error("暂存区没有可用的文本差异。");
    if (patch.length > DRAFT_LIMIT) {
      const stat = await git(root, ["diff", "--cached", "--stat", "--no-color", base, "--", "."], {
        indexFile,
        limit: DRAFT_LIMIT,
        truncate: true,
      }).catch(() => Buffer.alloc(0));
      const statText = new TextDecoder("utf-8", { fatal: false }).decode(stat);
      const excerptBudget = Math.max(4096, DRAFT_LIMIT - Buffer.byteLength(statText) - 128);
      const excerpt = new TextDecoder("utf-8", { fatal: false }).decode(
        patch.subarray(0, excerptBudget),
      );
      return `${statText}\n${excerpt}\n... (truncated)`;
    }
    try {
      return new TextDecoder("utf-8", { fatal: true }).decode(patch);
    } catch {
      throw new Error("暂存差异不是 UTF-8 文本。");
    }
  } finally {
    await fs.rm(temporary, { recursive: true, force: true });
  }
}

async function branches(root) {
  if (!(await getRepoRoot(root))) throw new Error("当前项目没有 Git 仓库。");
  const fields = [
    "refname",
    "symref",
    "upstream",
    "objecttype",
    "objectname",
    "authorname",
    "subject",
    "committerdate:unix",
    "*objecttype",
    "*objectname",
    "*authorname",
    "*subject",
    "*committerdate:unix",
  ];
  const [ref, commit, remotes, raw] = await Promise.all([
    branchOf(root, false),
    headOf(root),
    text(root, ["remote", "-v"]),
    text(root, [
      "for-each-ref",
      "--format=" + fields.map((field) => "%(" + field + ")").join("%00"),
      "refs/heads/",
      "refs/remotes/",
      "refs/tags/",
    ]),
  ]);
  const urls = new Map();
  for (const line of remotes.split("\n")) {
    const match = /^([^\t]+)\t(.*) \(fetch\)$/.exec(line);
    if (!match) continue;
    const github =
      /^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)([a-z0-9_-]+)\/([a-z0-9_.-]+)$/i.exec(
        match[2].replace(/\.git$/i, ""),
      );
    urls.set(
      match[1],
      github && ![".", ".."].includes(github[2]) ? github[1] + "/" + github[2] : "",
    );
  }
  const remotesByLength = [...urls.keys()].sort((a, b) => b.length - a.length);
  const fallback = urls.has("origin") ? "origin" : remotesByLength[0];
  const refs = [];
  for (const line of raw.split("\n")) {
    const [full, symbolic, upstream, ...objects] = line.split("\0");
    if (!full || symbolic) continue;
    const [, scope, ...parts] = full.split("/");
    const name = parts.join("/");
    const [kind, oid, author, subject, date] = objects[0] === "tag" ? objects.slice(5) : objects;
    if (name.startsWith("-") || kind !== "commit") continue;
    const remotePath = scope === "remotes" ? name : upstream.replace(/^refs\/remotes\//, "");
    const remote = remotesByLength.find((candidate) => remotePath.startsWith(candidate + "/"));
    const remoteBranch = remote
      ? remotePath.slice(remote.length + 1)
      : scope === "remotes"
        ? name.slice(name.indexOf("/") + 1)
        : "";
    const url = urls.get(remote ?? fallback);
    refs.push({
      ref: full,
      kind: { heads: "local", remotes: "remote", tags: "tag" }[scope],
      name,
      commit: oid,
      author,
      subject,
      time: Number(date) || null,
      upstream,
      current: ref === full,
      remote_branch: remoteBranch,
      github: url ? { repository: url, ref: remoteBranch || name } : null,
    });
  }
  return { head: { ref, commit }, refs };
}
async function checkout(ctx, body) {
  const repo = await getRepoRoot(ctx.root);
  if (!repo) throw new Error("当前项目没有 Git 仓库。");
  const { refs, head } = await branches(repo);
  if (head.ref !== body.head?.ref || head.commit !== body.head?.commit)
    throw conflict("当前 Git 分支或提交已更新，请重新选择。");
  let commit = head.commit;
  let target;
  if (body.ref != null) {
    target = refs.find((entry) => entry.ref === body.ref);
    if (!target || target.commit !== body.commit) throw conflict("目标引用已更新，请重新选择。");
    commit = target.commit;
  } else if (body.revision != null) {
    if (!/^[0-9a-fA-F]{4,64}$/.test(body.revision)) throw new Error("请输入有效的提交哈希。");
    commit = await text(repo, [
      "rev-parse",
      "--verify",
      "--end-of-options",
      body.revision + "^{commit}",
    ]);
  }
  let args;
  if (body.action === "create" || (body.action === "track" && target?.kind === "remote")) {
    if (
      typeof body.name !== "string" ||
      !body.name ||
      body.name.startsWith("-") ||
      body.name.includes("\0")
    )
      throw new Error("请输入有效的 Git 分支名称。");
    if ((await text(repo, ["check-ref-format", "--branch", body.name])) !== body.name)
      throw new Error("请输入有效的 Git 分支名称。");
    args =
      body.action === "track"
        ? ["--track", "-c", body.name, "--", target.ref]
        : ["--no-track", "-c", body.name, ...(commit ? ["--", commit] : [])];
  } else if (body.action === "detach" || (body.action === "checkout" && target?.kind === "tag")) {
    if (!commit) throw new Error("当前仓库尚无可签出的提交。");
    args = ["--detach", "--", commit];
  } else if (body.action === "checkout" && target?.kind === "remote") {
    const local = refs.find((entry) => entry.upstream === target.ref);
    if (local) {
      args = ["--", local.name];
      commit = local.commit;
    } else args = ["--track", "--", target.ref];
  } else if (body.action === "checkout" && target?.kind === "local") args = ["--", target.name];
  else throw new Error("请选择有效的 Git 签出操作。");
  if (commit !== head.commit && ctx.domain && ctx.build) {
    const manifest = path.relative(repo, path.join(ctx.root, "texsys.toml"));
    if (!/^100(?:644|755) blob /.test(await text(repo, ["ls-tree", commit, "--", manifest])))
      throw new Error("目标提交缺少当前项目的清单，请在终端切换。");
    const bytes = await git(repo, ["show", commit + ":" + manifest]);
    await ctx.domain("domain.validateCheckout", {
      manifest: new TextDecoder("utf8", { fatal: true }).decode(bytes),
    });
  }
  await git(repo, [
    "switch",
    "--no-guess",
    "--no-overwrite-ignore",
    "--no-recurse-submodules",
    "--no-merge",
    "--no-discard-changes",
    ...args,
  ]);
  return { name: await branchOf(repo, true), commit };
}

async function workingDiff(root, build, relative, staged) {
  const { status } = await statusOf(root, build);
  const item = status.entries.find((entry) => entry.path === relative);
  if (!item) throw new Error("该文件已不在当前项目变更中，请刷新。");
  if (staged && [" ", "?"].includes(item.index)) throw new Error("该文件没有已暂存的变更。");
  let raw;
  if (item.index === "?") {
    const file = await readFile({ root, build }, relative, { metadata: false });
    if (!file.previewable)
      return { path: relative, staged: false, content: file.reason, truncated: false };
    const lines = file.content.split("\n");
    if (!lines.at(-1)) lines.pop();
    raw = Buffer.from(
      "--- /dev/null\n+++ " +
        relative +
        "\n@@ -0,0 +1," +
        lines.length +
        " @@\n" +
        lines.map((line) => "+" + line).join("\n") +
        (file.content && !file.content.endsWith("\n") ? "\n\\ No newline at end of file" : ""),
    );
  } else
    raw = await git(
      root,
      [
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        ...(staged ? ["--cached"] : []),
        "--",
        relative,
        ...(item.original ? [item.original] : []),
      ],
      { limit: MAX_DIFF, truncate: true },
    );
  return {
    path: relative,
    staged,
    content: raw.subarray(0, MAX_DIFF).toString(),
    truncated: raw.length > MAX_DIFF,
  };
}
async function history(root, build, q) {
  const limit = Number(q.limit ?? 50);
  if (!Number.isInteger(limit) || limit < 1 || limit > 500)
    throw new Error("历史条数必须在 1 到 500 之间。");
  if (q.path) await workspacePath({ root, build }, q.path, { missing: true });
  if (!(await getRepoRoot(root)) || !(await headOf(root))) return { commits: [], truncated: false };
  const raw = await git(root, [
    "log",
    ...(q.path ? [] : ["--all"]),
    "HEAD",
    "--topo-order",
    "--max-count=" + (limit + 1),
    "--format=%H%x00%P%x00%s%x00%an%x00%aI%x00%D%x00",
    ...(q.path ? ["--", q.path] : []),
  ]);
  const fields = raw.toString().split("\0"),
    commits = [];
  for (let i = 0; i + 6 < fields.length; i += 6) {
    const [id, parents, subject, author, date, refs] = fields.slice(i, i + 6);
    commits.push({
      id: id.trim(),
      parents: parents.split(" ").filter(Boolean),
      subject,
      author,
      date,
      refs: refs ? refs.split(", ") : [],
    });
  }
  return { commits: commits.slice(0, limit), truncated: commits.length > limit };
}
async function commitDiff(root, build, q) {
  if (!/^[0-9a-f]{40,64}$/.test(q.id)) throw new Error("请选择有效的提交。");
  if (q.path) await workspacePath({ root, build }, q.path, { missing: true });
  const raw = await git(
    root,
    [
      "show",
      "--format=fuller",
      "--no-ext-diff",
      "--no-textconv",
      "--no-color",
      "--root",
      "--first-parent",
      q.id,
      "--",
      q.path || ".",
    ],
    { limit: MAX_DIFF, truncate: true },
  );
  const short = q.id.slice(0, 8);
  return {
    path: short,
    title: "提交 " + short + " · " + (q.path || "所选范围差异"),
    staged: false,
    historical: true,
    content: raw.subarray(0, MAX_DIFF).toString() || "此提交未更改当前管理范围内的文件。",
    truncated: raw.length > MAX_DIFF,
  };
}

async function change(root, build, body) {
  const { status } = await statusOf(root, build);
  const { action } = body;
  if (action === "init") {
    if (status.available) throw conflict("项目已经位于 Git 仓库中。");
    await git(root, ["init"]);
    return (await statusOf(root, build)).status;
  }
  validate(status, body.snapshot);
  const item = status.entries.find((entry) => entry.path === body.path);
  if (action === "commit") {
    if (
      typeof body.message !== "string" ||
      !body.message.trim() ||
      body.message.includes("\0") ||
      body.message.length > 4000
    )
      throw new Error("请输入最多 4000 字符的提交说明。");
    await stagedPaths(root, build, status);
    await git(root, ["commit", "-m", body.message.trim()]);
  } else if (action === "discard") {
    if (!item || item.worktree === " ") throw new Error("请选择未暂存的变更。");
    if (unresolved(item)) throw new Error("请先在编辑器或终端解决合并冲突。");
    const file = await workspacePath({ root, build }, item.path, { missing: true });
    if (item.index === "?") await fs.unlink(file);
    else await git(root, ["restore", "--worktree", "--", item.path]);
  } else if (["stage", "unstage", "stage_all", "unstage_all"].includes(action)) {
    const stage = action.startsWith("stage");
    const bulk = action.endsWith("_all");
    if (!bulk && !item) throw new Error("请选择当前项目中的变更文件。");
    const visible = bulk ? status.entries : [item];
    const candidates = visible.filter((entry) =>
      stage ? entry.worktree !== " " : ![" ", "?"].includes(entry.index),
    );
    const paths = [
      ...new Set(candidates.flatMap((entry) => [entry.path, entry.original]).filter(Boolean)),
    ];
    if (!paths.length)
      throw new Error(
        bulk
          ? "没有可操作的变更。"
          : stage
            ? "该文件没有未暂存的变更。"
            : "该文件没有已暂存的变更。",
      );
    for (const name of paths) {
      const file = await workspacePath({ root, build }, name, { missing: true });
      if (
        stage &&
        (await fs.lstat(file).then(
          () => true,
          () => false,
        ))
      )
        rejectPrivate([path.relative(status.repository, file)]);
    }
    if (stage) await git(root, ["add", "-A", "--", ...paths]);
    else if (status.head) await git(root, ["reset", "-q", "HEAD", "--", ...paths]);
    else
      await git(root, ["rm", "--cached", "--force", "--quiet", "--ignore-unmatch", "--", ...paths]);
  } else throw new Error("未知 Git 操作。");
  return (await statusOf(root, build)).status;
}

async function serializeRepo(root, run) {
  const previous = locks.get(root) ?? Promise.resolve();
  const pending = previous.catch(() => {}).then(run);
  locks.set(root, pending);
  try {
    return await pending;
  } finally {
    if (locks.get(root) === pending) locks.delete(root);
  }
}
export async function handleGit(ctx, method, query = {}, body = {}) {
  if (method === "git.branchIdentity") {
    try {
      if (!(await getRepoRoot(ctx.root))) return { kind: "unversioned" };
      const name = await branchOf(ctx.root, true);
      if (name) return { kind: "branch", name };
      const commit = await text(ctx.root, ["rev-parse", "--short", "HEAD"]);
      return { kind: "detached", name: commit };
    } catch {
      return { kind: "unavailable" };
    }
  }
  const scope = (method === "git.change" ? body : query).scope ?? "project";
  if (!["project", "repository"].includes(scope)) throw new Error("未知的源码管理范围。");
  const repo = await getRepoRoot(ctx.root);
  const root = scope === "repository" && repo ? repo : ctx.root;
  const build = root === ctx.root ? ctx.build : "build";
  const prefix = root === ctx.root ? "" : path.relative(root, ctx.root);
  switch (method) {
    case "git.status":
      return { ...(await statusOf(root, build)).status, project_prefix: prefix };
    case "git.change":
      return serializeRepo(repo ?? root, async () => ({
        ...(await change(root, build, body)),
        project_prefix: prefix,
      }));
    case "git.branches":
      return branches(ctx.root);
    case "git.checkout":
      return serializeRepo(repo ?? root, () => checkout(ctx, body));
    case "git.diff":
      return workingDiff(root, build, query.path, query.staged === "true");
    case "git.history":
      return history(ctx.root, ctx.build, query);
    case "git.commitDiff":
      return commitDiff(root, build, query);
    default:
      throw new Error("Unknown Git method.");
  }
}
