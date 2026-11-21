export type RunCategory = "physical-verification" | "pex" | "simulation" | "custom";

export type LaunchConfigType =
  | "texsys-verify"
  | "texsys-pex"
  | "texsys-sysda"
  | "texsys-sim"
  | "texsys-cli"
  | "python"
  | "debugpy"
  | "node"
  | "shell";

export type LaunchConfig = {
  name: string;
  type: LaunchConfigType | string;
  request?: "launch" | "attach" | string;
  category?: RunCategory;
  badge?: string;
  description?: string;
  // texsys-verify
  action?: string;
  targets?: string[];
  tier?: number;
  // texsys-pex
  routing?: string;
  discipline?: string;
  scene?: boolean;
  mode?: "auto" | "pre-layout" | "post-layout";
  // texsys-sim & texsys-pex eval
  scenario?: string;
  backend?: "scipy" | "openmodelica" | string;
  pexMode?: "auto" | "pre-layout" | "post-layout";
  // texsys-sysda
  intent?: string;
  topK?: number;
  fmu?: string;
  output?: string;
  pdkModule?: string;
  // generic / VS Code launch.json compatible fields
  program?: string;
  command?: string;
  args?: string[];
  cwd?: string;
  env?: Record<string, string>;
};

export type ResolvedRunItem = {
  id: string;
  name: string;
  type: string;
  category: RunCategory;
  source: "launch.json" | "auto";
  badge: string;
  description?: string;
  command: string;
  config: LaunchConfig;
  artifactHints?: string[];
};

export type LaunchJsonParseResult = {
  version: string;
  configurations: LaunchConfig[];
  error?: string;
};

export type RunRecord = {
  id: string;
  itemId: string;
  name: string;
  category: RunCategory;
  badge: string;
  command: string;
  startedAt: string;
  revision: string;
  state: "running" | "dispatched";
  artifactHints?: string[];
};

function quoteShellArg(arg: string): string {
  if (/^[A-Za-z0-9_./:@=+-]+$/.test(arg)) return arg;
  return `'${arg.replace(/'/g, `'\\''`)}'`;
}

/** Strip JSONC comments (// and /* *\/) and trailing commas while preserving strings. */
export function stripJsonCommentsAndTrailingCommas(input: string): string {
  let out = "";
  let inString = false;
  let escaped = false;
  let i = 0;
  while (i < input.length) {
    const ch = input[i];
    const next = input[i + 1];
    if (inString) {
      out += ch;
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      i += 1;
      continue;
    }
    if (ch === '"') {
      inString = true;
      out += ch;
      i += 1;
      continue;
    }
    if (ch === "/" && next === "/") {
      i += 2;
      while (i < input.length && input[i] !== "\n") i += 1;
      continue;
    }
    if (ch === "/" && next === "*") {
      i += 2;
      while (i < input.length && !(input[i] === "*" && input[i + 1] === "/")) i += 1;
      i += 2;
      continue;
    }
    out += ch;
    i += 1;
  }
  return out.replace(/,\s*([}\]])/g, "$1");
}

export function parseLaunchJson(text: string): LaunchJsonParseResult {
  try {
    const cleaned = stripJsonCommentsAndTrailingCommas(text.trim());
    if (!cleaned) return { version: "0.2.0", configurations: [] };
    const parsed = JSON.parse(cleaned) as { version?: unknown; configurations?: unknown };
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { version: "0.2.0", configurations: [], error: "launch.json 根节点必须是对象" };
    }
    const version = typeof parsed.version === "string" ? parsed.version : "0.2.0";
    if (!Array.isArray(parsed.configurations)) {
      return { version, configurations: [], error: "launch.json 缺少 configurations 数组" };
    }
    const configurations: LaunchConfig[] = [];
    for (const entry of parsed.configurations) {
      if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
      const raw = entry as Record<string, unknown>;
      const name = typeof raw.name === "string" ? raw.name.trim() : "";
      const type = typeof raw.type === "string" ? raw.type.trim() : "";
      if (!name || !type) continue;
      configurations.push({
        ...(raw as LaunchConfig),
        name,
        type,
      });
    }
    return { version, configurations };
  } catch (error) {
    return {
      version: "0.2.0",
      configurations: [],
      error: error instanceof Error ? error.message : String(error),
    };
  }
}

export function inferCategory(config: LaunchConfig): RunCategory {
  if (
    config.category === "physical-verification" ||
    config.category === "pex" ||
    config.category === "simulation" ||
    config.category === "custom"
  ) {
    return config.category;
  }
  if (config.type === "texsys-verify") return "physical-verification";
  if (config.type === "texsys-pex") return "pex";
  if (config.type === "texsys-sysda" || config.type === "texsys-sim") return "simulation";
  return "custom";
}

export function inferBadge(config: LaunchConfig): string {
  if (config.badge) return config.badge;
  if (config.type === "texsys-verify") {
    const joined = `${config.name} ${(config.targets ?? []).join(" ")}`.toLowerCase();
    if (joined.includes("lvs")) return "LVS";
    if (joined.includes("drc")) return "DRC";
    if (joined.includes("domain-rc") || joined.includes("rc")) return "RC";
    if (config.action === "diagnostics") return "DIAG";
    if (config.action === "build") return "BUILD";
    return "CHECK";
  }
  if (config.type === "texsys-pex") {
    if (config.action === "eval") return config.mode === "pre-layout" ? "PRE" : "POST";
    if (config.action === "status") return "STAT";
    return "PEX";
  }
  if (config.type === "texsys-sysda") {
    if (config.action === "fmu-inspect") return "FMU";
    if (config.action === "pdk-inspect") return "PDK";
    return "SYSDA";
  }
  if (config.type === "texsys-sim") {
    return config.backend === "openmodelica" ? "DAE" : "SIM";
  }
  if (config.type === "python" || config.type === "debugpy") return "PY";
  if (config.type === "node") return "NODE";
  return "RUN";
}

function expandVars(value: string, vars: { workspaceFolder: string; activeFile?: string }): string {
  return value
    .replace(/\$\{workspaceFolder\}/g, vars.workspaceFolder)
    .replace(/\$\{file\}/g, vars.activeFile ?? "")
    .replace(/\$\{relativeFile\}/g, vars.activeFile ?? "");
}

export function buildCommandForConfig(
  config: LaunchConfig,
  vars: { workspaceFolder?: string; activeFile?: string; texsysCmd?: string } = {},
): string {
  const workspaceFolder = vars.workspaceFolder ?? ".";
  const activeFile = vars.activeFile ?? "";
  const texsys = vars.texsysCmd ?? "texsys";
  const sub = (s: string) => expandVars(s, { workspaceFolder, activeFile });
  const extraArgs = (config.args ?? []).map((a) => quoteShellArg(sub(a)));

  if (config.type === "texsys-verify") {
    const action = config.action ?? "check";
    if (action === "build") {
      const parts = [texsys, "build"];
      for (const target of config.targets ?? []) {
        parts.push("--target", quoteShellArg(sub(target)));
      }
      return [...parts, ...extraArgs].join(" ");
    }
    if (action === "diagnostics") {
      const parts = [texsys, "diagnostics"];
      if (typeof config.tier === "number") parts.push("--tier", String(config.tier));
      return [...parts, ...extraArgs].join(" ");
    }
    if (action === "package-test") {
      return [texsys, "package", "test", ...extraArgs].join(" ");
    }
    return [texsys, "check", ...extraArgs].join(" ");
  }

  if (config.type === "texsys-pex") {
    const action = config.action ?? "extract";
    if (action === "status") return [texsys, "pex", "status", ...extraArgs].join(" ");
    if (action === "eval") {
      const parts = [texsys, "pex", "eval"];
      if (config.scenario) parts.push("--scenario", quoteShellArg(sub(config.scenario)));
      if (config.mode) parts.push("--mode", quoteShellArg(config.mode));
      if (config.backend) parts.push("--backend", quoteShellArg(config.backend));
      return [...parts, ...extraArgs].join(" ");
    }
    const parts = [texsys, "pex", "extract"];
    if (config.routing) parts.push("--routing", quoteShellArg(sub(config.routing)));
    if (config.discipline) parts.push("--discipline", quoteShellArg(config.discipline));
    if (config.scene !== false) parts.push("--scene");
    return [...parts, ...extraArgs].join(" ");
  }

  if (config.type === "texsys-sysda") {
    const action = config.action ?? "synthesize";
    if (action === "fmu-inspect" && config.fmu) {
      return [texsys, "sysda", "fmu-inspect", quoteShellArg(sub(config.fmu)), ...extraArgs].join(
        " ",
      );
    }
    if (action === "pdk-inspect" && config.pdkModule) {
      return [
        texsys,
        "sysda",
        "pdk-inspect",
        quoteShellArg(sub(config.pdkModule)),
        ...extraArgs,
      ].join(" ");
    }
    const parts = [texsys, "sysda", "synthesize"];
    if (config.intent) parts.push(quoteShellArg(sub(config.intent)));
    if (typeof config.topK === "number") parts.push("--top-k", String(config.topK));
    if (config.fmu) parts.push("--fmu", quoteShellArg(sub(config.fmu)));
    if (config.output) parts.push("--output", quoteShellArg(sub(config.output)));
    return [...parts, ...extraArgs].join(" ");
  }

  if (config.type === "texsys-sim") {
    const parts = config.pexMode
      ? [texsys, "pex", "eval", "--mode", quoteShellArg(config.pexMode)]
      : [texsys, "evaluate"];
    if (config.scenario) parts.push("--scenario", quoteShellArg(sub(config.scenario)));
    if (config.backend) parts.push("--backend", quoteShellArg(config.backend));
    return [...parts, ...extraArgs].join(" ");
  }

  if (config.type === "texsys-cli") {
    const cmd = config.command ? sub(config.command) : "check";
    return [texsys, cmd, ...extraArgs].join(" ");
  }

  if (config.type === "python" || config.type === "debugpy") {
    const prog = config.program ? quoteShellArg(sub(config.program)) : "";
    return ["python3", ...(prog ? [prog] : []), ...extraArgs].join(" ");
  }

  if (config.type === "node") {
    const prog = config.program ? quoteShellArg(sub(config.program)) : "";
    return ["node", ...(prog ? [prog] : []), ...extraArgs].join(" ");
  }

  const base = config.command
    ? sub(config.command)
    : config.program
      ? quoteShellArg(sub(config.program))
      : "";
  return [base, ...extraArgs].filter(Boolean).join(" ");
}

/** Extract target names from a project's texsys.toml without pulling in a TOML parser. */
export function extractTargetsFromManifest(tomlText: string): string[] {
  const targets = new Set<string>();
  const defaultMatch = tomlText.match(/default_targets\s*=\s*\[([\s\S]*?)\]/);
  if (defaultMatch) {
    for (const m of defaultMatch[1].matchAll(/"([^"]+)"/g)) {
      if (m[1]) targets.add(m[1]);
    }
  }
  for (const m of tomlText.matchAll(/^\s*name\s*=\s*"([^"]+)"/gm)) {
    if (m[1] && (m[1].includes(":") || m[1].includes("lvs") || m[1].includes("drc"))) {
      targets.add(m[1]);
    }
  }
  for (const m of tomlText.matchAll(/^\s*target\s*=\s*"([^"]+)"/gm)) {
    if (m[1]) targets.add(m[1]);
  }
  return [...targets];
}

function classifyManifestTargetBadge(target: string): { badge: string; category: RunCategory } {
  const lower = target.toLowerCase();
  if (lower.includes("lvs")) return { badge: "LVS", category: "physical-verification" };
  if (lower.includes("drc") || lower.includes("signoff")) {
    return { badge: "DRC", category: "physical-verification" };
  }
  if (lower.includes("transient") || lower.includes("dynamics") || lower.includes("ride-through")) {
    return { badge: "SIM", category: "simulation" };
  }
  if (
    lower.includes("domain-rc") ||
    lower.includes("clearance") ||
    lower.includes("pressure") ||
    lower.includes("netlist")
  ) {
    return { badge: "RC", category: "physical-verification" };
  }
  return { badge: "BUILD", category: "physical-verification" };
}

export function discoverAutomaticConfigs(
  files: readonly string[],
  tomlText = "",
  vars: { workspaceFolder?: string; activeFile?: string; texsysCmd?: string } = {},
): ResolvedRunItem[] {
  const items: ResolvedRunItem[] = [];
  const hasTexsysProject = files.some((f) => f === "texsys.toml") || tomlText.trim().length > 0;
  const hasRouting = files.some(
    (f) => f.endsWith(".routing.json") || f.endsWith("/routing.json") || f === "routing.json",
  );
  const scenarios = files.filter((f) => f.includes("scenarios/") && f.endsWith(".json")).sort();
  const intents = files.filter((f) => f.endsWith(".intent.json")).sort();
  const fmus = files.filter((f) => f.endsWith(".fmu")).sort();
  const manifestTargets = extractTargetsFromManifest(tomlText);

  const push = (id: string, config: LaunchConfig, artifactHints?: string[]) => {
    items.push({
      id,
      name: config.name,
      type: config.type,
      category: inferCategory(config),
      source: "auto",
      badge: inferBadge(config),
      description: config.description,
      command: buildCommandForConfig(config, vars),
      config,
      artifactHints,
    });
  };

  if (hasTexsysProject) {
    push(
      "auto:verify:check",
      {
        name: "Formal Check (texsys check)",
        type: "texsys-verify",
        action: "check",
        badge: "CHECK",
        description: "SDL 形式检查、端口拓扑与领域静态规则门禁",
      },
      ["build/diagnostics.json"],
    );
    push(
      "auto:verify:build",
      {
        name: "Full Build & Sign-Off (texsys build)",
        type: "texsys-verify",
        action: "build",
        badge: "BUILD",
        description: "确定性编译图纸、OpenUSD 场景、清册与签核证据",
      },
      ["build/build.json", "build/checks/drc-signoff-report.json"],
    );
    push(
      "auto:verify:diagnostics",
      {
        name: "All-Tier Diagnostics (Tier 1–3)",
        type: "texsys-verify",
        action: "diagnostics",
        badge: "DIAG",
        description: "刷新全量双锚定诊断并同步至问题面板",
      },
      ["build/diagnostics.json"],
    );
  }

  // Expose individual manifest targets (LVS / DRC / RC / transient) directly in Run & Verify!
  for (const target of manifestTargets) {
    const { badge, category } = classifyManifestTargetBadge(target);
    push(`auto:target:${target}`, {
      name: `${badge}: ${target}`,
      type: "texsys-verify",
      action: "build",
      targets: [target],
      category,
      badge,
      description: "按目标执行",
    });
  }

  // PEX Extraction & Pre/Post-Layout
  if (hasTexsysProject || hasRouting) {
    push(
      "auto:pex:extract",
      {
        name: "PEX Parasitic Extract + 3D CAE Scene",
        type: "texsys-pex",
        action: "extract",
        scene: true,
        badge: "PEX",
        description: "从三维路由提取管阻、阻抗与光衰，执行 LVS 核对并生成 CAE 色标层",
      },
      ["build/scenes/pex-routing.usda", "build/overlay/latest.overlay.json"],
    );
    push("auto:pex:status", {
      name: "PEX Status & Budget Summary",
      type: "texsys-pex",
      action: "status",
      badge: "STAT",
      description: "查看当前寄生参数提取与预算裕量状态",
    });
  }

  // Dual-loop SysDA synthesis intents
  for (const intent of intents) {
    const base = intent.split("/").pop() ?? intent;
    push(
      `auto:sysda:${intent}`,
      {
        name: `SysDA Dual-Loop Synthesis (${base})`,
        type: "texsys-sysda",
        action: "synthesize",
        intent,
        topK: 8,
        badge: "SYSDA",
        description: "快循环多目标帕累托综合 → 慢循环多灰盒故障穿越与 PID 抗振荡签核",
      },
      [
        "build/sysda/dual-loop-report.md",
        "build/sysda/pareto-and-signoff.svg",
        "build/sysda/recommended-layout.usda",
      ],
    );
  }

  // Transient & high-precision OpenModelica scenarios + Post-Layout PEX eval
  for (const scenario of scenarios) {
    const label = (scenario.split("/").pop() ?? scenario).replace(/\.json$/i, "");
    push(`auto:pex-eval:${scenario}`, {
      name: `Post-Layout Eval (${label})`,
      type: "texsys-pex",
      action: "eval",
      scenario,
      mode: "post-layout",
      backend: "scipy",
      badge: "POST",
      description: "将 PEX 提取寄生参数无损反注后执行后仿复算",
    });
    push(`auto:sim-scipy:${scenario}`, {
      name: `SciPy Transient (${label})`,
      type: "texsys-sim",
      scenario,
      backend: "scipy",
      badge: "SIM",
      description: "集总热水力动态瞬态仿真（SciPy 后端）",
    });
    push(`auto:sim-om:${scenario}`, {
      name: `OpenModelica DAE (${label})`,
      type: "texsys-sim",
      scenario,
      backend: "openmodelica",
      badge: "DAE",
      description: "导出 Modelica 方程并调用 OpenModelica DASSL 高精度交叉求解",
    });
  }

  for (const fmu of fmus) {
    const label = fmu.split("/").pop() ?? fmu;
    push(`auto:fmu:${fmu}`, {
      name: `Inspect FMU Grey-Box (${label})`,
      type: "texsys-sysda",
      action: "fmu-inspect",
      fmu,
      badge: "FMU",
      description: "检查 FMI 2.0/3.0 灰盒端口、单位与加密 IP 摘要",
    });
  }

  return items;
}

export function resolveLaunchItems(
  launchDoc: LaunchJsonParseResult | undefined,
  autoItems: readonly ResolvedRunItem[],
  vars: { workspaceFolder?: string; activeFile?: string; texsysCmd?: string } = {},
): ResolvedRunItem[] {
  const manual: ResolvedRunItem[] = (launchDoc?.configurations ?? []).map((config, idx) => ({
    id: `launch:${idx}:${config.name}`,
    name: config.name,
    type: config.type,
    category: inferCategory(config),
    source: "launch.json",
    badge: inferBadge(config),
    description: config.description,
    command: buildCommandForConfig(config, vars),
    config,
  }));
  return [...manual, ...autoItems];
}

export function generateDefaultLaunchJson(
  autoItems: readonly ResolvedRunItem[],
  projectName?: string,
): string {
  const picked = autoItems.slice(0, 6).map((item) => {
    const cfg: Record<string, unknown> = {
      name: item.config.name,
      type: item.config.type,
      request: "launch",
    };
    if (item.config.action) cfg.action = item.config.action;
    if (item.config.targets?.length) cfg.targets = item.config.targets;
    if (item.config.scene !== undefined) cfg.scene = item.config.scene;
    if (item.config.intent) cfg.intent = item.config.intent;
    if (item.config.topK !== undefined) cfg.topK = item.config.topK;
    if (item.config.scenario) cfg.scenario = item.config.scenario;
    if (item.config.mode) cfg.mode = item.config.mode;
    if (item.config.backend) cfg.backend = item.config.backend;
    return cfg;
  });

  if (picked.length === 0) {
    picked.push(
      {
        name: "Formal Check (DRC / LVS / Static)",
        type: "texsys-verify",
        request: "launch",
        action: "check",
      },
      {
        name: "PEX Parasitic Extraction + 3D CAE Overlay",
        type: "texsys-pex",
        request: "launch",
        action: "extract",
        scene: true,
      },
      {
        name: "SysDA Dual-Loop Synthesis (Fast Pareto + Slow Co-Sim)",
        type: "texsys-sysda",
        request: "launch",
        action: "synthesize",
        intent: "src/aidc.intent.json",
        topK: 8,
      },
    );
  }

  const header = `// Tex Studio 运行与验证配置（兼容 VS Code launch.json）${projectName ? ` — ${projectName}` : ""}\n// 支持类型: texsys-verify | texsys-pex | texsys-sysda | texsys-sim | python | shell\n`;
  return header + JSON.stringify({ version: "0.2.0", configurations: picked }, null, 2) + "\n";
}

const EVIDENCE_SUFFIXES = [
  "dual-loop-report.md",
  "pareto-and-signoff.svg",
  "recommended-layout.usda",
  "drc-signoff-report.json",
  "acceptance-report.md",
  "pex-routing.usda",
  "latest.overlay.json",
  "build.json",
];

export function discoverEvidenceFiles(files: readonly string[]): string[] {
  return files
    .filter((file) =>
      EVIDENCE_SUFFIXES.some((suffix) => file.endsWith(`/${suffix}`) || file === suffix),
    )
    .sort();
}
