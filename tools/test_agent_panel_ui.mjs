import test from "node:test";
import assert from "node:assert/strict";
import Module from "node:module";
import path from "node:path";
import esbuild from "esbuild-wasm";
import React, { act } from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><head></head><body></body>", {
  url: "http://localhost/",
  pretendToBeVisual: true,
});
for (const name of [
  "window",
  "document",
  "Element",
  "HTMLElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "HTMLTextAreaElement",
  "FileReader",
  "Node",
  "Event",
  "MouseEvent",
  "KeyboardEvent",
  "localStorage",
  "sessionStorage",
  "requestAnimationFrame",
  "cancelAnimationFrame",
])
  globalThis[name] = dom.window[name];
globalThis.PointerEvent =
  dom.window.PointerEvent ??
  class PointerEvent extends dom.window.MouseEvent {
    constructor(type, init = {}) {
      super(type, init);
      this.pointerId = init.pointerId ?? 1;
      this.isPrimary = init.isPrimary ?? true;
    }
  };
dom.window.PointerEvent = globalThis.PointerEvent;
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
dom.window.HTMLElement.prototype.showPopover = function () {};
dom.window.HTMLElement.prototype.hidePopover = function () {};
dom.window.HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
const { createRoot } = await import("react-dom/client");

function loadStudioModule(source) {
  const filename = path.resolve("src/texsys/assets/studio", source);
  const result = esbuild.buildSync({
    stdin: {
      contents: `export * from "./${source}"; export { setStudioHost } from "./studio-host";`,
      resolveDir: path.dirname(filename),
    },
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    packages: "external",
    loader: { ".css": "empty" },
  });
  const loaded = new Module(filename);
  loaded.paths = Module._nodeModulePaths(process.cwd());
  loaded._compile(result.outputFiles[0].text, filename);
  return loaded.exports;
}
const { AgentPanel, setStudioHost } = loadStudioModule("AgentPanel.tsx");
const { Icon } = loadStudioModule("ui.tsx");

const ROOT = "/workspace/project";
const SCRATCH = "/tmp/agent-scratch";
const NOW = Date.now() / 1000;

const FLASH_ID = '["deepseek-official","deepseek-flash"]';
const PRO_ID = '["deepseek-official","deepseek-v4-pro"]';
const GLM_ID = '["magpie-responses","glm-5"]';
const KIMI_ID = '["kimi-coding","kimi-k2.5"]';

const modelOption = (current = FLASH_ID) => ({
  id: "model",
  name: "Model",
  category: "model",
  type: "select",
  currentValue: current,
  options: [
    {
      group: "deepseek-official",
      name: "DeepSeek",
      options: [
        { value: FLASH_ID, name: "DeepSeek-V4.1-Flash" },
        {
          value: PRO_ID,
          name: "DeepSeek-V4-Pro",
          description: "适合复杂工程推理。",
        },
      ],
    },
    {
      group: "magpie-responses",
      name: "Magpie · Responses",
      options: [
        {
          value: GLM_ID,
          name: "GLM-5",
          description: "快速中文通用模型。",
        },
      ],
    },
    {
      group: "kimi-coding",
      name: "kimi-coding",
      options: [{ value: KIMI_ID, name: "Kimi K2.5" }],
    },
  ],
});

const modelMeta = {
  [FLASH_ID]: {
    providerName: "DeepSeek",
    contextWindow: 1048576,
    defaultEffort: "high",
    efforts: ["off", "low", "high", "max"],
  },
  [PRO_ID]: {
    providerName: "DeepSeek",
    contextWindow: 1048576,
    defaultEffort: "high",
    efforts: ["off", "low", "high", "max"],
  },
  [GLM_ID]: {
    providerName: "Magpie · Responses",
    contextWindow: 200000,
    defaultEffort: "",
    efforts: ["", "medium", "high"],
  },
  [KIMI_ID]: {
    providerName: "kimi-coding",
    contextWindow: 262144,
  },
};

const reasoningOption = (current = "high", efforts = ["off", "low", "high", "max"]) => ({
  id: "reasoning_effort",
  name: "Reasoning effort",
  category: "thought_level",
  type: "select",
  currentValue: current,
  options: efforts.map((value) => ({
    value,
    name: value[0].toUpperCase() + value.slice(1),
  })),
});

/** In-memory Studio agent API (ADR-0035) with preloaded catalog, mode endpoint and session log. */
function backend({ available = true, history = [], goalTool = true, workspace = "project" } = {}) {
  const state = { requests: [], sessions: new Map(), history: [...history], next: 1 };
  const summaryOf = (session) => ({
    id: session.id,
    workspace: session.workspace,
    title: session.title,
    mode: session.mode,
    state: session.state,
    error: "",
    created_at: NOW,
    updated_at: NOW,
    seq: session.events.length,
    cwd: ROOT,
    stderr: "",
    kernel: { name: "DeepSeek Harness", version: "0.0.1" },
    resumed: session.resumed,
  });
  state.emit = (id, ...events) => {
    const session = state.sessions.get(id);
    for (const event of events) {
      session.events.push({ seq: session.events.length + 1, ...event });
      if (event.type === "state") session.state = event.state;
      if (event.type === "configured") session.config = event.configOptions;
    }
    for (const wake of session.waiters.splice(0)) wake();
  };
  const create = (id, workspace, mode = "agent", replay = []) => {
    const session = {
      id,
      workspace,
      mode,
      title: "",
      state: "starting",
      events: [],
      waiters: [],
      config: [],
      resumed: replay.length > 0,
    };
    state.sessions.set(id, session);
    state.emit(id, ...replay, { type: "state", state: "starting", error: "" });
    setTimeout(
      () =>
        state.emit(
          id,
          { type: "configured", configOptions: [modelOption(), reasoningOption()] },
          { type: "state", state: "ready", error: "" },
        ),
      1,
    );
    return session;
  };
  state.reply = (id, text) =>
    state.emit(
      id,
      {
        type: "update",
        update: { sessionUpdate: "agent_message_chunk", content: { type: "text", text } },
      },
      { type: "turn_end", stopReason: "end_turn" },
      { type: "state", state: "ready", error: "" },
    );
  setStudioHost({
    async request({ method, query, body }, signal) {
      state.requests.push([method, body]);
      if (method === "files.list")
        return { files: ["src/room.json", "src/cooling.json", "README.md"] };
      if (method === "agent.state") {
        return {
          kernel: {
            id: "deepseek-harness",
            name: "DeepSeek Harness",
            command: "dsh --profile acp",
            available,
            goalTool,
            permissionModes: ["auto", "full", "custom"],
            reason: available ? "" : "未找到命令 dsh。",
          },
          ...(available
            ? { catalog: { configOptions: [modelOption(), reasoningOption()], modelMeta } }
            : {}),
          diagnostics: [],
          sessions: [...state.sessions.values()]
            .filter((item) => item.state !== "closed")
            .map(summaryOf),
          history: state.history,
          root: workspace === "empty" ? SCRATCH : ROOT,
          workspace,
        };
      }
      if (method === "agent.create") {
        const id = `s${state.next++}`;
        return summaryOf(create(id, workspace, body.mode ?? "agent"));
      }
      if (method === "agent.mode") {
        const session = state.sessions.get(body.session);
        session.mode = body.mode;
        return summaryOf(session);
      }
      if (method === "agent.resume") {
        const entry = state.history.find((item) => item.id === body.session);
        const session = create(body.session, workspace, entry.mode ?? "agent", [
          { type: "user", text: entry.title, context: [] },
          {
            type: "update",
            update: {
              sessionUpdate: "agent_message_chunk",
              content: { type: "text", text: "旧回答" },
            },
          },
          { type: "turn_end", stopReason: "end_turn" },
          { type: "history", count: 3 },
        ]);
        session.title = entry.title;
        return summaryOf(session);
      }
      if (method === "agent.events") {
        const session = state.sessions.get(query.session);
        if (!session) throw new Error("智能体会话不存在或已关闭。");
        const after = Number(query.after);
        if (session.events.length <= after)
          await new Promise((resolve, reject) => {
            session.waiters.push(resolve);
            signal?.addEventListener("abort", () => reject(new Error("aborted")));
          });
        return {
          session: summaryOf(session),
          events: session.events.filter((event) => event.seq > after),
          seq: session.events.length,
          reset: false,
        };
      }
      if (method === "agent.prompt") {
        const session = state.sessions.get(body.session);
        session.title ||= body.text;
        state.emit(
          body.session,
          { type: "user", text: body.text, context: body.context },
          { type: "state", state: "prompting", error: "" },
        );
        return summaryOf(session);
      }
      if (method === "agent.config") {
        const session = state.sessions.get(body.session);
        const optionsList = session.config.map((option) => {
          if (option.id !== body.config) return option;
          if (body.config === "reasoning_effort") {
            return body.value === "off"
              ? reasoningOption("off", ["off"])
              : reasoningOption(body.value);
          }
          return { ...option, currentValue: body.value };
        });
        state.emit(body.session, { type: "configured", configOptions: optionsList });
        return { ok: true };
      }
      if (method === "agent.close") {
        state.emit(body.session, { type: "state", state: "closed", error: "" });
        return { closed: body.session };
      }
      if (method === "agent.deleteHistory") {
        state.history = state.history.filter((item) => item.id !== body.session);
        return { deleted: body.session };
      }
      return { ok: true };
    },
  });
  state.posts = (endpoint) =>
    state.requests.filter(([url, body]) => url === endpoint && body).map(([, body]) => body);
  return state;
}

const flush = async (rounds = 6) => {
  for (let index = 0; index < rounds; index += 1)
    await act(async () => new Promise((resolve) => setTimeout(resolve, 5)));
};

async function mount(t, props = {}) {
  document.body.innerHTML = '<div id="app"></div>';
  const root = createRoot(document.getElementById("app"));
  const opened = [];
  const workspace = props.workspace ?? "project";
  await act(async () =>
    root.render(
      React.createElement(AgentPanel, {
        workspace,
        visible: true,
        maximized: props.maximized ?? false,
        contextRequests: props.contextRequests,
        openFile: (file, ...location) =>
          opened.push([file, ...location.filter((value) => value !== undefined)]),
        reviewChanges: () => opened.push(["scm"]),
        onToggleMaximize: () => opened.push(["maximize"]),
      }),
    ),
  );
  t.after(async () => act(async () => root.unmount()));
  return { opened };
}

const text = () => document.body.textContent;
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const button = (label) =>
  $$("button").find(
    (item) => item.getAttribute("aria-label") === label || item.textContent.trim() === label,
  );
const tabs = () => $$('[role="tab"]').map((tab) => tab.querySelector(".ag-tab-title").textContent);
async function click(element) {
  await act(async () => {
    element.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
  });
}
async function typeInto(selector, value) {
  const area = $(selector);
  const proto =
    area instanceof dom.window.HTMLTextAreaElement
      ? dom.window.HTMLTextAreaElement.prototype
      : dom.window.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
  await act(async () => {
    setter.call(area, value);
    area.selectionStart = area.selectionEnd = value.length;
    area.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
  });
  return area;
}
const type = (value) => typeInto(".ag-input", value);
async function key(name, init = {}) {
  await act(async () => {
    $(".ag-input").dispatchEvent(
      new dom.window.KeyboardEvent("keydown", { key: name, bubbles: true, ...init }),
    );
  });
}
function reset() {
  sessionStorage.clear();
  localStorage.clear();
}

test("header has 3 direct actions without ⋯ menu, hero omits invented logo, and preloaded model appears immediately", async (t) => {
  const api = backend();
  reset();
  const { opened } = await mount(t);
  await flush();
  assert.deepEqual(tabs(), ["新会话"]);
  assert.equal($('[role="tab"]').getAttribute("aria-selected"), "true");
  assert.equal($(".ag-tab-close"), null, "single tab hides close button");
  assert.deepEqual(
    $$(".ag-tabbar-actions > button").map((item) => item.getAttribute("aria-label")),
    ["新建会话", "对话历史", "最大化面板大小"],
  );
  assert.equal(button("更多智能体操作"), undefined);
  assert.equal(button("关闭智能体面板"), undefined);
  assert.equal($(".ag-hero-mark"), null, "no invented logo mark in hero");
  const { renderToStaticMarkup } = await import("react-dom/server");
  assert.equal(
    renderToStaticMarkup(React.createElement(Icon, { name: "logo" })),
    renderToStaticMarkup(React.createElement(Icon, { name: "grid" })),
    "logo icon removed from ui.tsx registry (falls back to grid)",
  );

  await click(button("最大化面板大小"));
  assert.deepEqual(opened, [["maximize"]]);

  assert.match(text(), /看清系统/);
  assert.match($(".ag-hero-title").textContent, /验证每一次修改/);
  assert.equal($(".ag-hero-accent").textContent, "验证");
  assert.equal($(".ag-suggestion"), null, "standard mode has no task suggestions");
  assert.equal($(".ag-input").placeholder, "有什么想问的？@ 提及，/ 使用命令");
  assert.doesNotMatch(text(), /Harness|默认权限|本会话自动批准工具授权|用量|Credit|倍/);
  assert.equal($(".ag-mode-picker"), null);
  assert.deepEqual(
    $$(".ag-composer-toolbar button").map((item) => item.getAttribute("aria-label") || item.title),
    ["添加", "会话权限", "上下文窗口", "选择模型", "添加附件", "发送"],
  );
  assert.equal($(".ag-picker .ag-picker-label").textContent, "DeepSeek-V4.1-Flash");
  assert.equal(button("发送").disabled, true);
  assert.equal(api.posts("agent.create").length, 0, "no kernel process before first send");
  assert.equal($(".ag-chip"), null, "draft starts with no references");
});

test("the plus command applies Plan in read-only and permissions can be restored before implementation", async (t) => {
  const api = backend();
  reset();
  await mount(t);
  await flush();

  await type("核对冷通道设计");
  await click(button("添加"));
  const row = (name) =>
    $$(".ag-command-menu [role=option]").find((item) => item.textContent.startsWith(name));
  assert.equal(row("目标").disabled, false);
  assert.equal(row("压缩上下文"), undefined);
  await click(row("计划模式"));
  assert.equal($(".ag-input").value, "/plan 核对冷通道设计");
  await key("Enter");
  await flush(10);
  assert.equal(api.posts("agent.create")[0].mode, "ask");
  assert.equal(api.posts("agent.prompt")[0].text, "/plan 核对冷通道设计");
  assert.equal($(".ag-permission-picker").textContent.trim(), "请求批准");
  await act(async () => api.reply("s1", "已给出方案。"));
  await flush();

  await click($(".ag-permission-picker"));
  assert.deepEqual(
    $$(".ag-permission-menu .ag-menu-item-label").map((item) => item.textContent),
    ["请求批准", "帮我批准", "完全访问权限", "自定义 (config.toml)"],
  );
  assert.equal($$(".ag-permission-menu .ag-menu-item-detail").length, 4);
  assert.match($(".ag-permission-head").textContent, /应如何批准智能体操作？了解更多/);
  await click(button("了解更多"));
  assert.match($(".ag-permission-help").textContent, /\[agent\.permissions\]/);
  await click($(".ag-permission-menu [data-permission=auto]"));
  await flush();
  assert.equal($(".ag-permission-picker").textContent.trim(), "帮我批准");
  await click($(".ag-permission-picker"));
  await click($(".ag-permission-menu [data-permission=full]"));
  const warning = $('dialog[role="alertdialog"]');
  assert.ok(warning?.open);
  assert.equal(document.activeElement, button("取消"));
  assert.match(warning.textContent, /运行智能体的账户能访问的文件，包括工作区以外的文件/);
  assert.equal(
    api.posts("agent.mode").some(({ mode }) => mode === "full"),
    false,
  );
  await click(button("取消"));
  assert.equal($('dialog[role="alertdialog"]'), null);
  assert.equal($(".ag-permission-picker").textContent.trim(), "帮我批准");

  await click($(".ag-permission-picker"));
  await click($(".ag-permission-menu [data-permission=full]"));
  await click(button("确认开启"));
  await flush();
  assert.equal($(".ag-permission-picker").textContent.trim(), "完全访问");
  await click($(".ag-permission-picker"));
  await click($(".ag-permission-menu [data-permission=custom]"));
  await flush();
  assert.equal($(".ag-permission-picker").textContent.trim(), "自定义");
  await click($(".ag-permission-picker"));
  await click($(".ag-permission-menu [data-permission=agent]"));
  await flush();
  assert.deepEqual(api.posts("agent.mode"), [
    { session: "s1", mode: "auto" },
    { session: "s1", mode: "full" },
    { session: "s1", mode: "custom" },
    { session: "s1", mode: "agent" },
  ]);
  assert.equal($(".ag-permission-picker").textContent.trim(), "请求批准");

  await type("/go");
  await key("Enter");
  assert.equal($(".ag-input").value, "/goal ");
  await type("/goal 完成约定的检查");
  await key("Enter");
  await flush(10);
  assert.equal(api.posts("agent.prompt")[1].text, "/goal 完成约定的检查");
});

test("the paperclip triggers the native file input, attaches only on send, and usage comes from the kernel", async (t) => {
  const api = backend();
  reset();
  await mount(t);
  await flush();
  await click(button("上下文窗口"));
  assert.equal($(".ag-usage-percent").textContent, "0% 已用");
  assert.equal($(".ag-usage-tokens").textContent, "已用 0 Token，共 1m Token");
  await type("对比文件");
  const input = $(".ag-attachment-input");
  let pickerInvocations = 0;
  input.addEventListener("click", () => pickerInvocations++);
  await click(button("添加附件"));
  assert.equal(pickerInvocations, 1);
  assert.equal(input.type, "file");
  assert.equal(input.multiple, true);
  assert.equal($(".ag-mention-menu"), null);
  const file = new dom.window.File(["local notes"], "local.txt", { type: "text/plain" });
  Object.defineProperty(input, "files", { configurable: true, value: [file] });
  await act(async () => input.dispatchEvent(new dom.window.Event("change", { bubbles: true })));
  assert.match($(".ag-composer .ag-chips").textContent, /local\.txt/);
  assert.equal($(".ag-input").value, "对比文件");
  assert.equal(api.posts("agent.prompt").length, 0);
  await key("Enter");
  await flush(20);
  assert.deepEqual(api.posts("agent.prompt")[0], {
    session: "s1",
    text: "对比文件",
    context: [],
    attachments: [{ name: "local.txt", mimeType: "text/plain", data: "bG9jYWwgbm90ZXM=" }],
  });
  await act(async () =>
    api.emit("s1", {
      type: "update",
      update: { sessionUpdate: "usage_update", used: 2500, size: 10000 },
    }),
  );
  await flush();
  await click(button("上下文窗口"));
  assert.equal($(".ag-usage-percent").textContent, "25% 已用");
  assert.equal($(".ag-usage-tokens").textContent, "已用 2.5k Token，共 10k Token");
  assert.equal($(".ag-usage-tokens").title, "已用 2,500 Token，共 10,000 Token");
});

test("Enter starts a session without implicit editor context", async (t) => {
  const api = backend();
  reset();
  await mount(t);
  await flush();
  assert.equal(api.posts("agent.prompt").length, 0);

  await type("检查冷通道温度");
  await key("Enter");
  await flush(10);
  assert.equal(api.posts("agent.create").length, 1);
  assert.deepEqual(api.posts("agent.prompt"), [
    { session: "s1", text: "检查冷通道温度", context: [] },
  ]);
  assert.deepEqual(tabs(), ["检查冷通道温度"]);
  assert.ok(button("停止"), "send turns into stop while prompting");
  await act(async () => api.reply("s1", "冷通道温度 **正常**。"));
  await flush();
  assert.match($(".ag-message").textContent, /冷通道温度/);
  assert.ok(button("复制回答"));
  assert.equal($(".ag-hero"), null);
});

test("@ mentions add project files as chips and attach them to prompts", async (t) => {
  const api = backend();
  reset();
  await mount(t);
  await flush();
  await type("对比 @coo");
  await flush();
  const menu = $(".ag-mention-menu");
  assert.ok(menu, "mention menu opens");
  assert.match(menu.textContent, /cooling\.json/);
  await key("Enter");
  await flush();
  assert.equal($(".ag-input").value, "对比 ");
  assert.deepEqual(
    $$(".ag-composer .ag-chip").map((chip) => chip.textContent),
    ["cooling.json"],
  );
  await key("Enter");
  await flush(10);
  assert.deepEqual(api.posts("agent.prompt")[0].context, ["src/cooling.json"]);
});

test("only retained explicit references are sent, with the editor selection snapshot", async (t) => {
  const api = backend();
  reset();
  const contextRequests = new EventTarget();
  const { opened } = await mount(t, { contextRequests });
  const selection = {
    kind: "selection",
    path: "src/room.json",
    text: '  "cooling": true',
    range: { startLine: 2, startColumn: 1, endLine: 3, endColumn: 1 },
  };
  const add = (detail) =>
    contextRequests.dispatchEvent(new CustomEvent("add-reference", { detail }));
  await act(async () => {
    add({ kind: "file", path: selection.path });
    add(selection);
    add(selection);
  });
  const drop = new dom.window.Event("drop", { bubbles: true, cancelable: true });
  const directory = { kind: "directory", path: "src", label: "src" };
  Object.defineProperty(drop, "dataTransfer", {
    value: {
      types: ["application/x-texsys-agent-context"],
      getData: () => JSON.stringify(directory),
    },
  });
  await act(async () => $(".ag-input").dispatchEvent(drop));
  assert.ok(drop.defaultPrevented);
  assert.deepEqual(
    $$(".ag-composer .ag-chip-label").map((chip) => chip.textContent),
    ["room.json", "room.json 2", "src"],
  );
  assert.equal(button("移除 room.json").tagName, "BUTTON");
  await click(button("移除 room.json"));
  await click(button("room.json 2"));
  assert.deepEqual(opened, [["src/room.json", 2, 1]]);
  await type("核对片段");
  await key("Enter");
  await flush(10);
  assert.deepEqual(api.posts("agent.prompt")[0].context, [selection, directory]);
  assert.equal($(".ag-composer .ag-chips"), null);
  assert.ok($(".ag-user .ag-chip-label"));
});

test("model catalog supports search, model-specific settings and switching thinking off and back on", async (t) => {
  const api = backend();
  reset();
  await mount(t);
  await flush();
  await click($(".ag-picker"));
  await flush();
  assert.equal(
    api.posts("agent.create").length,
    0,
    "preloaded catalog avoids premature session start",
  );

  const menu = $(".ag-model-menu");
  assert.ok(menu);
  assert.deepEqual(
    $$(".ag-model-menu .ag-menu-label").map((item) => item.textContent),
    ["DeepSeek", "Magpie · Responses", "kimi-coding"],
  );
  assert.deepEqual(
    $$(".ag-model-menu .ag-menu-item-label").map((item) => item.textContent),
    ["DeepSeek-V4.1-Flash", "DeepSeek-V4-Pro", "GLM-5", "Kimi K2.5"],
  );
  assert.doesNotMatch(menu.textContent, /x$|倍|折扣|自定义/);

  const rows = $$(".ag-model-menu .ag-menu-row");
  assert.equal(rows.length, 3, "only the 3 configurable models render trailing ✎ buttons");
  for (const row of rows) {
    const editBtn = row.querySelector('[aria-label="模型设置"]');
    assert.ok(editBtn);
    assert.equal(
      editBtn.getAttribute("title"),
      null,
      "noTooltip removes browser native title tooltip",
    );
  }
  const kimiItem = $$(".ag-model-menu .ag-menu-item").find((item) => /Kimi/.test(item.textContent));
  assert.equal(kimiItem.closest(".ag-menu-row"), null, "Kimi K2.5 has no efforts so no ✎ button");

  await typeInto(".ag-model-search", "glm");
  assert.deepEqual(
    $$(".ag-model-menu .ag-menu-item-label").map((item) => item.textContent),
    ["GLM-5"],
  );
  await typeInto(".ag-model-search", "nomatch");
  assert.match(menu.textContent, /没有匹配的模型/);
  await typeInto(".ag-model-search", "");

  const proRow = $$(".ag-model-menu .ag-menu-row").find((item) => /V4-Pro/.test(item.textContent));
  await act(async () =>
    proRow
      .querySelector(".ag-menu-item")
      .dispatchEvent(new dom.window.MouseEvent("mouseover", { bubbles: true })),
  );
  assert.match($(".ag-flyout").textContent, /适合复杂工程推理/);
  assert.match($(".ag-flyout").textContent, /提供方DeepSeek/);

  await click(proRow.querySelector('[aria-label="模型设置"]'));
  const settings = $(".ag-flyout.is-settings");
  assert.ok(settings);
  assert.match(settings.textContent, /1M默认/);
  assert.match(settings.textContent, /思考模式/);
  assert.equal(settings.querySelector('[role="switch"]'), null);
  assert.match(
    [...settings.querySelectorAll(".ag-menu-item")].find((item) => /高/.test(item.textContent))
      .textContent,
    /默认/,
  );

  const thinkingRow = (label) =>
    $$(".ag-flyout.is-settings .ag-menu-item").find((item) => item.textContent === label);
  await click(thinkingRow("关闭"));
  assert.equal(thinkingRow("关闭").getAttribute("aria-selected"), "true");
  assert.equal(thinkingRow("低").disabled, false);
  await click(thinkingRow("低"));
  await flush();
  assert.deepEqual(JSON.parse(localStorage.getItem("texsys.agent.modelPrefs")), {
    model: PRO_ID,
    reasoning: "low",
    reasoningByModel: { [PRO_ID]: "low" },
  });

  // Selecting GLM-5 in a draft must use its own levels even though the catalog defaults to Flash.
  await click($$(".ag-model-menu .ag-menu-item").find((item) => item.textContent === "GLM-5"));
  await click($(".ag-picker"));
  const glmRow = $$(".ag-model-menu .ag-menu-row").find((item) => /GLM-5/.test(item.textContent));
  await click(glmRow.querySelector('[aria-label="模型设置"]'));
  assert.deepEqual(
    $$(".ag-flyout.is-settings .ag-flyout-items:last-child .ag-menu-item-label").map(
      (item) => item.textContent,
    ),
    ["默认", "中", "高"],
  );
  await click(thinkingRow("高"));
  await click(thinkingRow("默认"));
  assert.equal(thinkingRow("默认").getAttribute("aria-selected"), "true");
  assert.equal(
    JSON.parse(localStorage.getItem("texsys.agent.modelPrefs")).reasoningByModel[GLM_ID],
    "",
  );
  await act(async () =>
    document.dispatchEvent(new dom.window.KeyboardEvent("keydown", { key: "Escape" })),
  );
  await act(async () =>
    document.dispatchEvent(new dom.window.KeyboardEvent("keydown", { key: "Escape" })),
  );

  // Returning to DeepSeek-V4-Pro applies its remembered effort with the first prompt.
  await click($(".ag-picker"));
  await click($$(".ag-model-menu .ag-menu-item").find((item) => /V4-Pro/.test(item.textContent)));
  await type("分析冷通道气流");
  await key("Enter");
  await flush(10);
  assert.deepEqual(api.posts("agent.config"), [
    { session: "s1", config: "model", value: PRO_ID },
    { session: "s1", config: "reasoning_effort", value: "low" },
  ]);

  await act(async () => api.reply("s1", "答复"));
  await flush();
  await click($(".ag-picker"));
  const liveProRow = $$(".ag-model-menu .ag-menu-row").find((item) =>
    /V4-Pro/.test(item.textContent),
  );
  await click(liveProRow.querySelector('[aria-label="模型设置"]'));
  await click(thinkingRow("关闭"));
  await flush();
  assert.deepEqual(reasoningOption("off", ["off"]), api.sessions.get("s1").config[1]);
  assert.equal(thinkingRow("关闭").getAttribute("aria-selected"), "true");
  assert.equal(thinkingRow("高默认").disabled, false);
  await click(thinkingRow("高默认"));
  await flush();
  assert.equal(thinkingRow("高默认").getAttribute("aria-selected"), "true");
  assert.deepEqual(api.posts("agent.config").slice(2), [
    { session: "s1", config: "reasoning_effort", value: "off" },
    { session: "s1", config: "reasoning_effort", value: "high" },
  ]);
});

test("tabs, history resume and delete keep each conversation separate", async (t) => {
  const api = backend({
    history: [
      { id: "h1", title: "核算冷却塔", created_at: NOW - 60, updated_at: NOW - 60, live: false },
      {
        id: "h2",
        title: "旧的拓扑讨论",
        created_at: NOW - 86400 * 40,
        updated_at: NOW - 86400 * 40,
        live: false,
      },
    ],
  });
  reset();
  await mount(t);
  await flush();
  await type("第一个会话");
  await key("Enter");
  await flush(10);
  await click(button("新建会话"));
  assert.deepEqual(tabs(), ["第一个会话", "新会话"]);
  assert.ok($(".ag-hero"));

  await click(button("对话历史"));
  await flush();
  const picker = $(".ag-history");
  assert.match(picker.textContent, /对话历史/);
  assert.equal(picker.style.top, "8px", "history opens at the viewport top");
  assert.equal(
    picker.style.left,
    `${window.innerWidth / 2}px`,
    "history centers in the viewport independently of the trigger (JSDOM has zero element width)",
  );
  assert.deepEqual(
    $$(".ag-history .ag-menu-label").map((label) => label.textContent),
    ["今天", "更早"],
  );
  const row = $$(".ag-history .ag-menu-item").find((item) => /核算冷却塔/.test(item.textContent));
  await click(row);
  await flush(10);
  assert.deepEqual(api.posts("agent.resume"), [{ session: "h1" }]);
  assert.deepEqual(tabs(), ["第一个会话", "核算冷却塔"], "resume reuses the blank tab");
  assert.match(text(), /旧回答/);
  assert.ok($(".ag-history-divider"));

  await click(button("对话历史"));
  await flush();
  const target = $$(".ag-history-row").find((item) => /旧的拓扑讨论/.test(item.textContent));
  await click(target.querySelector(".ag-history-delete"));
  assert.match($(".ag-history-confirm").textContent, /删除此记录？/);
  await click($(".ag-history-confirm .is-danger"));
  await flush();
  assert.deepEqual(api.posts("agent.deleteHistory"), [{ session: "h2" }]);

  const first = $$('[role="tab"]')[0];
  await click(first.querySelector(".ag-tab-close"));
  await flush();
  assert.deepEqual(api.posts("agent.close"), [{ session: "s1" }]);
  assert.deepEqual(tabs(), ["核算冷却塔"]);
  assert.equal($(".ag-tab-close"), null, "close button hides again when back to a single tab");
});

test("single tab hides close button and new session can create multiple blank tabs", async (t) => {
  backend();
  reset();
  await mount(t);
  await flush();
  assert.deepEqual(tabs(), ["新会话"]);
  assert.equal($(".ag-tab-close"), null);

  await click(button("新建会话"));
  await flush();
  assert.deepEqual(tabs(), ["新会话", "新会话"]);
  assert.equal($$('[role="tab"]')[1].getAttribute("aria-selected"), "true");
  assert.equal($$(".ag-tab-close").length, 2);

  await click($$(".ag-tab-close")[0]);
  await flush();
  assert.deepEqual(tabs(), ["新会话"]);
  assert.equal($(".ag-tab-close"), null);
});

test("empty workspace explains isolation and a missing kernel disables the composer", async (t) => {
  backend({ available: false, workspace: "empty" });
  reset();
  await mount(t, { workspace: "empty" });
  await flush();
  assert.match(text(), /当前未打开项目/);
  assert.match(text(), /DeepSeek Harness 不可用/);
  assert.match(text(), /npm --prefix desktop run setup:agent/);
  assert.equal($(".ag-input").disabled, true);
  assert.equal($(".ag-chip"), null);
  assert.equal($(".ag-input").placeholder, "有什么想问的？/ 使用命令");
});

test("texsys:agent-new-session event opens a fresh draft session when current tab has messages", async (t) => {
  const api = backend();
  reset();
  await mount(t);
  await flush();
  await type("检查冷站水力平衡");
  await key("Enter");
  await flush(10);
  assert.deepEqual(tabs(), ["检查冷站水力平衡"]);

  await act(async () => {
    window.dispatchEvent(new window.CustomEvent("texsys:agent-new-session"));
  });
  await flush();
  assert.deepEqual(tabs(), ["检查冷站水力平衡", "新会话"]);
  assert.equal($$('[role="tab"]')[1].getAttribute("aria-selected"), "true");
  assert.ok($(".ag-hero"));
  assert.equal(api.posts("agent.create").length, 1);
});

test("hero empty state centers the block optically and horizontally while left-aligning text", async () => {
  const { readFileSync } = await import("node:fs");
  const { parse } = Module.createRequire(import.meta.resolve("vite"))("postcss");
  const root = parse(readFileSync("src/texsys/assets/studio/agent/agent-ds.css", "utf8"));
  const rules = new Map();
  root.walkRules((rule) => {
    const declarations = {};
    rule.walkDecls((decl) => {
      declarations[decl.prop] = decl.value;
    });
    rules.set(rule.selector, { ...rules.get(rule.selector), ...declarations });
  });

  assert.equal(rules.get(".ag-scroll")?.display, "flex");
  assert.equal(rules.get(".ag-scroll")?.["flex-direction"], "column");
  assert.equal(rules.get(".ag-transcript")?.flex, "0 0 auto");

  const hero = rules.get(".ag-hero") ?? {};
  assert.equal(hero["box-sizing"], "border-box");
  assert.equal(hero.flex, "1 0 auto");
  assert.equal(hero.width, "fit-content");
  assert.equal(hero["max-width"], "100%");
  assert.equal(hero["margin-inline"], "auto");
  assert.equal(hero["text-align"], "left");
  assert.equal(rules.get(".ag-hero::before")?.flex, "4 0 0");
  assert.equal(rules.get(".ag-hero::after")?.flex, "5 0 0");
  assert.equal(rules.get(".ag-hero-notice")?.["max-width"], "280px");
});
