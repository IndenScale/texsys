/**
 * Bridge between host/container DeepSeek Harness configuration (~/.dsh) and
 * Tex Studio's agent backend. Reads provider/model/credential-ref definitions
 * without ever exposing secret values, writes per-mode `--patch` overlays, and
 * emits a single-line JSON catalog snapshot on stdout.
 */
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const EFFORT_LABELS = {
  "": "Provider default",
  off: "Off",
  minimal: "Minimal",
  low: "Low",
  medium: "Medium",
  standard: "Standard",
  high: "High",
  xhigh: "XHigh",
  max: "Max",
};

function loadYaml(dshExecutable) {
  const candidates = [];
  if (dshExecutable) {
    try {
      candidates.push(fs.realpathSync(dshExecutable));
    } catch {
      // Ignore unresolvable mock executables in tests.
    }
  }
  candidates.push(import.meta.url);
  for (const base of candidates) {
    try {
      const yaml = createRequire(base)("js-yaml");
      if (typeof yaml.Type === "function" && yaml.DEFAULT_SCHEMA) {
        const jsTag = new yaml.Type("tag:yaml.org,2002:js", {
          kind: "scalar",
          construct: (data) => data,
        });
        const schema = yaml.DEFAULT_SCHEMA.extend([jsTag]);
        return { parse: (raw) => yaml.load(raw, { schema }) };
      }
      if (
        typeof yaml.defineScalarTag === "function" &&
        yaml.CORE_SCHEMA &&
        typeof yaml.Schema === "function"
      ) {
        const jsTag = yaml.defineScalarTag("tag:yaml.org,2002:js", {
          resolve: (v) => v,
          identify: () => false,
        });
        const schema = new yaml.Schema([...yaml.CORE_SCHEMA.tags, jsTag]);
        return { parse: (raw) => yaml.load(raw, { schema }) };
      }
      if (typeof yaml.load === "function") {
        return { parse: (raw) => yaml.load(raw) };
      }
    } catch {
      // Try next resolution base.
    }
  }
  return { parse: (raw) => JSON.parse(raw) };
}

async function loadBuiltinPiAi(dshExecutable) {
  if (!dshExecutable) return () => [];
  try {
    const req = createRequire(fs.realpathSync(dshExecutable));
    const pkgPath = fs.realpathSync(req.resolve("@deepseek-ai/dsh-llm-pi-ai/package.json"));
    const pkgDir = path.dirname(pkgPath);
    for (const rel of [
      "node_modules/@earendil-works/pi-ai/dist/providers/all.js",
      "../../@earendil-works/pi-ai/dist/providers/all.js",
    ]) {
      const candidate = path.resolve(pkgDir, rel);
      if (fs.existsSync(candidate)) {
        const { getBuiltinModels } = await import(pathToFileURL(candidate).href);
        if (typeof getBuiltinModels !== "function") continue;
        const modelUrl = pathToFileURL(path.resolve(path.dirname(candidate), "../models.js"));
        const { getSupportedThinkingLevels } = await import(modelUrl.href).catch(() => ({}));
        return (provider) =>
          getBuiltinModels(provider).map((model) => ({
            ...model,
            efforts: model.reasoning ? getSupportedThinkingLevels?.(model) : undefined,
          }));
      }
    }
  } catch {
    // Built-in catalog unavailable (for example, synthetic test executable).
  }
  return () => [];
}

function hasAutoReview(dshExecutable) {
  try {
    createRequire(fs.realpathSync(dshExecutable)).resolve(
      "@deepseek-ai/dsh-experimental-auto-review",
    );
    return true;
  } catch {
    return false;
  }
}

function hasGoalTool(dshExecutable) {
  try {
    const req = createRequire(fs.realpathSync(dshExecutable));
    req.resolve("@deepseek-ai/dsh-tool-goal");
    req.resolve("@deepseek-ai/dsh-goal-round-driver");
    return true;
  } catch {
    return false;
  }
}

function readText(file) {
  try {
    return fs.readFileSync(file, "utf8");
  } catch {
    return undefined;
  }
}

function parseDotEnvKeys(raw) {
  const keys = new Set();
  if (!raw) return keys;
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const eq = trimmed.indexOf("=");
    if (eq <= 0) continue;
    const name = trimmed
      .slice(0, eq)
      .trim()
      .replace(/^export\s+/, "");
    const value = trimmed.slice(eq + 1).trim();
    if (name && value) keys.add(name);
  }
  return keys;
}

function collectConfiguredRefs(dshHome, yaml) {
  const refs = new Set();
  for (const [key, value] of Object.entries(process.env)) {
    if (typeof value === "string" && value.length > 0) refs.add(key);
  }
  for (const key of parseDotEnvKeys(readText(path.join(dshHome, ".env")))) {
    refs.add(key);
  }
  const credsRaw = readText(path.join(dshHome, ".credentials.yaml"));
  if (credsRaw) {
    try {
      const parsed = yaml.parse(credsRaw);
      if (parsed && typeof parsed === "object" && parsed.refs && typeof parsed.refs === "object") {
        for (const [key, value] of Object.entries(parsed.refs)) {
          if (value !== null && value !== undefined && String(value).length > 0) refs.add(key);
        }
      }
    } catch {
      // Ignore malformed credentials file here; dsh reports its own diagnostics.
    }
  }
  return refs;
}

function resolveDshHome() {
  const explicit = process.env.DSH_HOME?.trim();
  if (explicit) return explicit;
  const primary = path.join(os.homedir(), ".dsh");
  if (fs.existsSync(primary)) return primary;
  if (fs.existsSync("/run/host-dsh")) return "/run/host-dsh";
  return primary;
}

function isContainer() {
  return (
    process.env.DSH_BRIDGE_REWRITE_LOOPBACK === "1" ||
    fs.existsSync("/.containerenv") ||
    fs.existsSync("/run/.containerenv")
  );
}

function rewriteLoopbackUrl(url) {
  if (typeof url !== "string") return url;
  return url.replace(
    /^http:\/\/(?:127\.0\.0\.1|localhost)(?=:|\/|$)/i,
    "http://host.containers.internal",
  );
}

function mergeProviderData(target, source) {
  for (const [id, entry] of Object.entries(source)) {
    if (!entry || typeof entry !== "object") continue;
    target[id] = structuredClone(entry);
  }
}

function loadLayeredDshConfig(dshHome, yaml) {
  const providers = {};
  let defaultRoute;

  const settingsRaw = readText(path.join(dshHome, "settings.yaml"));
  if (settingsRaw) {
    try {
      const doc = yaml.parse(settingsRaw);
      if (doc && typeof doc === "object" && !Array.isArray(doc)) {
        const piAi = doc["llm-pi-ai"];
        if (piAi?.providers && typeof piAi.providers === "object") {
          mergeProviderData(providers, piAi.providers);
        }
        const def = doc["agent-default-model"];
        if (def?.provider && def?.model) {
          defaultRoute = { provider: String(def.provider), model: String(def.model) };
        }
      }
    } catch {
      // Ignore malformed settings file.
    }
  }

  for (const profile of ["desktop", "acp"]) {
    const patchRaw = readText(path.join(dshHome, "profiles", profile, "cordis.patch.yml"));
    if (!patchRaw) continue;
    try {
      const entries = yaml.parse(patchRaw);
      if (!Array.isArray(entries)) continue;
      for (const entry of entries) {
        if (!entry || typeof entry !== "object") continue;
        if (
          entry.id === "llm-pi-ai" &&
          entry.config?.providers &&
          typeof entry.config.providers === "object"
        ) {
          mergeProviderData(providers, entry.config.providers);
        } else if (
          entry.id === "agent-default-model" &&
          entry.config?.provider &&
          entry.config?.model
        ) {
          defaultRoute = {
            provider: String(entry.config.provider),
            model: String(entry.config.model),
          };
        }
      }
    } catch {
      // Ignore malformed profile patch.
    }
  }

  if (isContainer()) {
    for (const provider of Object.values(providers)) {
      if (typeof provider.baseURL === "string") {
        provider.baseURL = rewriteLoopbackUrl(provider.baseURL);
      }
    }
  }

  return { providers, defaultRoute };
}

function normalizeEfforts(declared, builtinEfforts, configuredDefault) {
  if (declared === false) return {};
  const efforts = declared
    ? Object.keys(EFFORT_LABELS).filter((level) => Object.hasOwn(declared, level))
    : builtinEfforts;
  if (!efforts?.some((level) => level !== "off")) return {};
  if (efforts.includes(configuredDefault)) return { efforts, defaultEffort: configuredDefault };
  return { efforts: ["", ...efforts], defaultEffort: "" };
}

function buildCatalog(providers, configuredRefs, getBuiltinModels, preferredRoute) {
  const groups = [];
  const modelMeta = {};
  const availableValues = new Set();

  if (configuredRefs.has("DEEPSEEK_API_KEY")) {
    const officialModels = [
      {
        id: "deepseek-flash",
        name: "DeepSeek-V4.1-Flash",
        contextWindow: 1048576,
        maxTokens: 256000,
        vision: true,
      },
      {
        id: "deepseek-v4-pro",
        name: "DeepSeek-V4-Pro",
        description:
          "Stronger agentic coding, knowledge, and difficult reasoning; suited to complex or quality-critical tasks at higher cost.",
        contextWindow: 1048576,
        maxTokens: 256000,
        vision: true,
      },
    ];
    groups.push({
      group: "deepseek-official",
      name: "DeepSeek",
      options: officialModels.map((model) => {
        const value = JSON.stringify(["deepseek-official", model.id]);
        availableValues.add(value);
        modelMeta[value] = {
          providerName: "DeepSeek",
          contextWindow: model.contextWindow,
          maxTokens: model.maxTokens,
          vision: model.vision,
          defaultEffort: "high",
          efforts: ["off", "low", "high", "max"],
        };
        return {
          value,
          name: model.name,
          ...(model.description ? { description: model.description } : {}),
        };
      }),
    });
  }

  for (const [providerId, provider] of Object.entries(providers)) {
    const apiKeyEnv = typeof provider.apiKeyEnv === "string" ? provider.apiKeyEnv : undefined;
    if (apiKeyEnv && !configuredRefs.has(apiKeyEnv)) continue;

    const providerName =
      typeof provider.displayName === "string" && provider.displayName.trim()
        ? provider.displayName.trim()
        : providerId;

    let builtinList;
    try {
      builtinList = getBuiltinModels(providerId) ?? [];
    } catch {
      builtinList = [];
    }
    const builtinById = new Map(builtinList.map((m) => [m.id, m]));
    const explicitModels =
      Array.isArray(provider.models) && provider.models.length > 0 ? provider.models : undefined;
    const rawModels = explicitModels ?? builtinList;
    if (rawModels.length === 0) continue;

    const options = rawModels.map((model) => {
      const id = String(model.id);
      const builtin = builtinById.get(id);
      const value = JSON.stringify([providerId, id]);
      availableValues.add(value);
      const input = Array.isArray(model.input)
        ? model.input
        : Array.isArray(builtin?.input)
          ? builtin.input
          : provider.defaultInput;
      const contextWindow =
        model.contextWindow ?? builtin?.contextWindow ?? provider.defaultContextWindow;
      const maxTokens = model.maxTokens ?? builtin?.maxTokens ?? provider.defaultMaxTokens;
      const declaredEfforts = explicitModels
        ? model.reasoningEfforts
        : provider.modelOverrides?.[id]?.reasoningEfforts;
      const { efforts, defaultEffort } = normalizeEfforts(
        declaredEfforts,
        builtin?.efforts,
        provider.reasoning,
      );
      modelMeta[value] = {
        providerName,
        ...(typeof contextWindow === "number" ? { contextWindow } : {}),
        ...(typeof maxTokens === "number" ? { maxTokens } : {}),
        vision: Array.isArray(input) && input.includes("image"),
        ...(defaultEffort !== undefined ? { defaultEffort } : {}),
        ...(efforts ? { efforts } : {}),
      };
      return {
        value,
        name: String(model.name || id),
        ...(typeof model.description === "string" && model.description
          ? { description: model.description }
          : {}),
      };
    });

    groups.push({ group: providerId, name: providerName, options });
  }

  let defaultRoute;
  if (preferredRoute) {
    const wantedValue = JSON.stringify([preferredRoute.provider, preferredRoute.model]);
    if (availableValues.has(wantedValue)) defaultRoute = preferredRoute;
  }
  if (!defaultRoute && groups.length > 0 && groups[0].options.length > 0) {
    try {
      const parsed = JSON.parse(groups[0].options[0].value);
      if (Array.isArray(parsed) && parsed.length === 2) {
        defaultRoute = { provider: parsed[0], model: parsed[1] };
      }
    } catch {
      // Ignore malformed value.
    }
  }

  const currentModelValue = defaultRoute
    ? JSON.stringify([defaultRoute.provider, defaultRoute.model])
    : "";
  const configOptions = [];
  if (groups.length > 0) {
    configOptions.push({
      id: "model",
      name: "Model",
      category: "model",
      type: "select",
      currentValue: currentModelValue,
      options: groups,
    });
    const currentMeta = modelMeta[currentModelValue];
    if (currentMeta?.efforts?.length) {
      configOptions.push({
        id: "reasoning_effort",
        name: "Reasoning effort",
        category: "thought_level",
        type: "select",
        currentValue: currentMeta.defaultEffort ?? currentMeta.efforts[0],
        options: currentMeta.efforts.map((effort) => ({
          value: effort,
          name: EFFORT_LABELS[effort] ?? effort,
        })),
      });
    }
  }

  return { defaultRoute, configOptions, modelMeta };
}

function writeAtomic(filePath, content) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmp = `${filePath}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, content, { encoding: "utf8", mode: 0o600 });
  fs.renameSync(tmp, filePath);
}

function buildPatches(providers, defaultRoute, patchDir, autoReview) {
  const base = [];
  if (Object.keys(providers).length > 0) {
    base.push({ id: "llm-pi-ai", name: "@deepseek-ai/dsh-llm-pi-ai", config: { providers } });
  }
  if (defaultRoute) {
    base.push({ id: "agent-default-model", config: defaultRoute });
    base.push({ id: "acp", config: defaultRoute });
  }

  const customPresets = Object.fromEntries(
    ["read-only", "workspace-write", "danger-full-access"].flatMap((sandbox) =>
      ["ask", "never"].map((approval) => [
        `texsys-custom-${sandbox}-${approval}`,
        { sandbox, approval },
      ]),
    ),
  );
  base.push({
    id: "permission",
    config: {
      presets: {
        "read-only": { sandbox: "read-only", approval: "ask" },
        "workspace-write": { sandbox: "workspace-write", approval: "ask" },
        "danger-full-access": { sandbox: "danger-full-access", approval: "never" },
        ...customPresets,
      },
    },
  });
  base.push({
    insert: [
      ...(autoReview
        ? [{ id: "auto-review", name: "@deepseek-ai/dsh-experimental-auto-review" }]
        : []),
      {
        id: "texsys-session-permission",
        name: fileURLToPath(new URL("./dsh_permissions.mjs", import.meta.url)),
      },
    ],
  });
  const agentPatch = [...base];
  const askPatch = [
    ...base,
    {
      id: "system-prompt",
      config: {
        personaPrefix:
          "You are a concise engineering Q&A assistant powered by the {{model}} model. Read and search the workspace to answer accurately without modifying files or running shell commands.",
      },
    },
    {
      id: "tool-fs",
      config: { read: true, readImage: true, write: false, edit: false, applyPatch: false },
    },
    ...[
      "tool-bash",
      "tool-pwsh",
      "tool-jobs",
      "tool-subagent",
      "tool-subagent-fork",
      "tool-subagent-control",
      "tool-workflow",
      "tool-todo",
      "tool-goal",
      "tool-plugin-manager",
      "tool-working-directory",
      "tool-web",
    ].map((id) => ({ id, disabled: true })),
  ];
  const teamPatch = [
    ...base,
    {
      id: "system-prompt",
      config: {
        personaPrefix:
          "You lead an engineering specialist team powered by the {{model}} model. Decompose complex tasks across parallel specialist teammates with spawn_teammate, coordinate findings, and verify deliverables.",
      },
    },
    { id: "tool-subagent-control", disabled: true },
    { id: "tool-subagent", disabled: true },
    { id: "tool-subagent-fork", disabled: true },
    {
      insert: [
        {
          id: "agent-team",
          name: "@deepseek-ai/dsh-experimental-agent-team",
          config: { maxMembers: 8, maxTasks: 256, maxMessageBytes: 65536, disposalTimeoutMs: 5000 },
        },
        {
          id: "tool-agent-team",
          name: "@deepseek-ai/dsh-experimental-tool-agent-team",
          config: { freshProvider: "spawn", forkProvider: "fork" },
        },
      ],
    },
  ];

  const variants = {
    agent: agentPatch,
    ask: askPatch,
    team: teamPatch,
    full: agentPatch,
    custom: agentPatch,
    // Direct effects in PTC run_code are outside the review pipeline.
    ...(autoReview ? { auto: [...agentPatch, { id: "tool-executor-ptc", disabled: true }] } : {}),
  };
  const paths = Object.fromEntries(
    Object.entries(variants).map(([mode, patch]) => {
      const file = path.join(patchDir, `patch-${mode}.yml`);
      writeAtomic(file, JSON.stringify(patch, null, 2) + "\n");
      return [mode, file];
    }),
  );
  return paths;
}

async function main() {
  const [, , dshExecutable = "", patchDir = path.join(os.tmpdir(), "texsys-dsh-patches")] =
    process.argv;
  const yaml = loadYaml(dshExecutable);
  const getBuiltinModels = await loadBuiltinPiAi(dshExecutable);
  const dshHome = resolveDshHome();
  const configuredRefs = collectConfiguredRefs(dshHome, yaml);
  const { providers, defaultRoute: preferredRoute } = loadLayeredDshConfig(dshHome, yaml);
  const { defaultRoute, configOptions, modelMeta } = buildCatalog(
    providers,
    configuredRefs,
    getBuiltinModels,
    preferredRoute,
  );
  const patches = buildPatches(providers, defaultRoute, patchDir, hasAutoReview(dshExecutable));
  process.stdout.write(
    JSON.stringify({
      defaultRoute,
      configOptions,
      modelMeta,
      patches,
      goalTool: hasGoalTool(dshExecutable),
    }) + "\n",
  );
}

await main();
