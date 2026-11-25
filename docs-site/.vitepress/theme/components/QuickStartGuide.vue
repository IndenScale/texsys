<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import manifest from "../../data/release-manifest.json";
import AnnotatedShot, { type ShotPin } from "./AnnotatedShot.vue";

type SurfaceId = "studio" | "cli" | "vscode" | "mcp";
type StudioOs = "macos" | "windows" | "linux";
type CliOs = "unix" | "windows";
type IdeTarget = "vscode" | "antigravity" | "zero-ext";
type McpMode = "auto" | "manual";

interface SurfaceOption {
  id: SurfaceId;
  badge: string;
  title: string;
  subtitle: string;
}

interface ShortcutRow {
  command: string;
  desc: string;
}

interface ResourceCard {
  tag: string;
  title: string;
  desc: string;
  href: string;
}

const VALID_SURFACES: SurfaceId[] = ["studio", "cli", "vscode", "mcp"];

const activeSurface = ref<SurfaceId>("studio");
const studioOs = ref<StudioOs>("macos");
const cliOs = ref<CliOs>("unix");
const ideTarget = ref<IdeTarget>("vscode");
const mcpMode = ref<McpMode>("auto");
const copiedKey = ref<string>("");
const showSourceRepo = ref<boolean>(false);
const showUvHint = ref<boolean>(false);
const showTroubleshoot = ref<boolean>(false);

const surfaceOptions: SurfaceOption[] = [
  {
    id: "studio",
    badge: `v${manifest.version}`,
    title: "Tex Studio 桌面端",
    subtitle: "独立桌面工作台",
  },
  {
    id: "cli",
    badge: "单行安装",
    title: "texsys CLI",
    subtitle: "终端与自动化引擎",
  },
  {
    id: "vscode",
    badge: "2+ IDEs",
    title: "IDE 扩展",
    subtitle: "VS Code / Antigravity",
  },
  {
    id: "mcp",
    badge: "MCP · 11 工具",
    title: "AI 智能体",
    subtitle: "规则护栏内协助改图",
  },
];

const studioPlatforms = computed(() => manifest.tracks.studio.platforms);

const activeStudioPlatform = computed(() => {
  if (studioOs.value === "windows") {
    return studioPlatforms.value.find((p) => p.id === "windows-x64") ?? studioPlatforms.value[0];
  }
  if (studioOs.value === "linux") {
    return studioPlatforms.value.find((p) => p.id === "linux-x64") ?? studioPlatforms.value[0];
  }
  return studioPlatforms.value.find((p) => p.id === "macos-arm64") ?? studioPlatforms.value[0];
});

const workbenchPins: ShotPin[] = [
  {
    num: 1,
    x: 11,
    y: 27,
    title: "项目文件与功能栏",
    desc: "左侧切换文件树、Git 差异、运行与验证及专业工作台。",
  },
  {
    num: 2,
    x: 45,
    y: 31,
    title: "源码与视图双栏",
    desc: "同一份模型文件可随时在源码编辑与图纸、3D 预览间切换对照。",
  },
  {
    num: 3,
    x: 34,
    y: 79,
    title: "问题面板与人工复核",
    desc: "集中展示未通过检查与待签核事项，点击条目直接跳到对应源码行。",
  },
  {
    num: 4,
    x: 78,
    y: 26,
    title: "文件属性面板",
    desc: "查看当前选中文件的路径、编码、保存状态与行数。",
  },
];

const editorPins: ShotPin[] = [
  {
    num: 1,
    x: 34,
    y: 20,
    title: "设备与管段参数",
    desc: "用清晰的结构化 JSON 描述管径、长度、阻力等工程参数。",
  },
  {
    num: 2,
    x: 42,
    y: 25,
    title: "显式来源与状态",
    desc: "每个关键参数都明确标注依据来源与状态（如 assumed），绝不暗中填默认值。",
  },
  {
    num: 3,
    x: 36,
    y: 29,
    title: "改一行数值即验证",
    desc: "试着改动 value 并保存，按 Cmd+Shift+D 重跑检查即可看到状态变化。",
  },
  {
    num: 4,
    x: 94,
    y: 12,
    title: "保存与视图切换",
    desc: "右上角可一键保存修改，或切换为关联图纸与布局预览。",
  },
];

const minimalInitCmd = `mkdir my-first-station && cd my-first-station
texsys init`;

const minimalSdlCmd = `cat <<'EOF' > src/system.sdl.json
{
  "schema_version": 1,
  "root": "TwoPumpLoop",
  "components": {
    "Pump": {
      "ports": {
        "inlet": { "direction": "in", "kind": "water" },
        "outlet": { "direction": "out", "kind": "water" }
      }
    },
    "TwoPumpLoop": {
      "instances": {
        "pump-01": { "component": "Pump" },
        "pump-02": { "component": "Pump" }
      },
      "connections": [
        { "from": "pump-01.outlet", "to": "pump-02.inlet" }
      ]
    }
  }
}
EOF`;

const cliUnixInstall = `curl -fsSL https://github.com/IndenScale/texsys/releases/download/v${manifest.version}/install.sh | sh`;
const cliWinInstall = `irm https://github.com/IndenScale/texsys/releases/download/v${manifest.version}/install.ps1 | iex`;
const uvUnixCmd = `curl -LsSf https://astral.sh/uv/install.sh | sh`;
const uvWinCmd = `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`;
const macQuarantineCmd = `xattr -dr com.apple.quarantine "/Applications/Tex Studio.app" && open -a "Tex Studio"`;

const starterPrompts = [
  {
    key: "prompt-1",
    label: "1. 检查工程与定位问题",
    text: "检查当前工程有没有未通过的规则或参数问题，列出涉及的文件和设备。",
  },
  {
    key: "prompt-2",
    label: "2. 汇总设备与负荷变化",
    text: "对比当前工作区与 HEAD 的工程语义变化，汇总设备与负荷增减。",
  },
  {
    key: "prompt-3",
    label: "3. 先预览改图再决定是否写入",
    text: "预览修改冷机容量的变更计划，先展示差异摘要，不要直接写入文件。",
  },
];

const shortcutsBySurface: Record<SurfaceId, ShortcutRow[]> = {
  studio: [
    {
      command: "Cmd + Shift + D / Ctrl + Shift + D",
      desc: "打开「运行与验证」面板，一键跑校验与仿真",
    },
    { command: "Cmd + S / Ctrl + S", desc: "保存当前源文件并触发实时规则检查" },
    { command: "Cmd + Shift + G / Ctrl + Shift + G", desc: "切换到「源代码管理」审查红绿行级差异" },
    { command: "编辑器右上角打开方式切换", desc: "在同一份文件上切换源码、图纸预览或布局编辑器" },
    { command: "texsys studio -p <目录>", desc: "在终端中直接启动桌面端并打开指定工程" },
  ],
  cli: [
    { command: "texsys init -p <目录>", desc: "初始化干净的标准工程骨架（不覆盖已有文件）" },
    {
      command: "texsys check",
      desc: "运行结构、接口与工程规则检查（0 通过 / 1 不满足 / 3 信息不足）",
    },
    { command: "texsys build", desc: "从同一份源文件编译生成图纸、设备清册与 3D 场景" },
    { command: "texsys diff --base HEAD", desc: "把文本改动翻译成设备增减、负荷变化与接口差异" },
    {
      command: "texsys diagnostics --format sarif",
      desc: "导出标准 SARIF 审查报告接入 GitHub / GitLab CI",
    },
  ],
  vscode: [
    {
      command: "Cmd + Shift + P / Ctrl + Shift + P",
      desc: "打开命令面板，输入 Texsys 调用扩展命令",
    },
    {
      command: "Texsys: Sync VS Code Tasks, Launch & MCP Configs",
      desc: "生成标准任务、调试与 MCP 配置文件",
    },
    {
      command: "Texsys: Run Verification / Build Task",
      desc: "在当前项目跑形式检查、出图或管线校核",
    },
    {
      command: "Texsys: Show Engineering Semantic Diff (vs HEAD)",
      desc: "按设备与负荷变动对比当前修改",
    },
    { command: "右键文件 → Open With...", desc: "在侧栏预览 .usda 3D 场景、图纸或编辑布局" },
  ],
  mcp: [
    {
      command: "texsys ide sync --vscode --mcp -p .",
      desc: "自动生成标准 .vscode/mcp.json 接入配置",
    },
    { command: "texsys_project_info", desc: "让智能体先摸清项目清单、目录与依赖锁状态" },
    { command: "texsys_diagnostics", desc: "读取精确定位到文件行列和设备实体的检查问题" },
    {
      command: "texsys_design_plan / texsys_design_apply",
      desc: "先校验生成修改计划摘要，确认无外部漂移后再落盘",
    },
    { command: "texsys_semantic_diff", desc: "总结本次改动影响了哪些设备、功耗与端口连接" },
  ],
};

const resourcesBySurface: Record<SurfaceId, ResourceCard[]> = {
  studio: [
    {
      tag: "工作台",
      title: "Tex Studio 工作台与 3D",
      desc: "学会剖切 3D 机房、点选构件跳源码与可视化拖动设备位姿。",
      href: "/docs/studio/workbench",
    },
    {
      tag: "运行",
      title: "运行验证与仿真可观测性",
      desc: "看懂四层运行任务、当前与过期证据区分及波形追溯。",
      href: "/docs/studio/run-and-verify",
    },
    {
      tag: "概念",
      title: "核心概念与术语速译",
      desc: "一分钟看懂 SSOT、PEX、PDK 等术语背后的工程直觉。",
      href: "/docs/get-started/concepts",
    },
    {
      tag: "案例",
      title: "AIDC 智算中心实战",
      desc: "在 GB300 液冷与韶关 407 机房真实案例中演练避障布线与签核。",
      href: "/docs/domains/aidc",
    },
  ],
  cli: [
    {
      tag: "结构",
      title: "项目目录与配置文件",
      desc: "厘清输入源码、外部工况资产与可重建产物目录的分界。",
      href: "/docs/get-started/project-layout",
    },
    {
      tag: "CI/CD",
      title: "无界面 CI/CD 与质量门禁",
      desc: "把工程校核接入 GitHub Actions 与 GitLab CI 合并门禁。",
      href: "/docs/workflows/ci-devops",
    },
    {
      tag: "签核",
      title: "读懂结果、证据与人工签核",
      desc: "区分程序跑通与工程合格，掌握退出码与证据复核规范。",
      href: "/docs/workflows/evidence-and-signoff",
    },
    {
      tag: "手册",
      title: "CLI 命令参考手册",
      desc: "查阅全部子命令、参数选项与默认行为。",
      href: "/docs/reference/cli",
    },
  ],
  vscode: [
    {
      tag: "集成",
      title: "VS Code / Antigravity 集成",
      desc: "了解扩展模式与零扩展模式的全部能力对比与命令清单。",
      href: "/docs/setup/ide-integration",
    },
    {
      tag: "建模",
      title: "声明式建模与双锚定诊断",
      desc: "深入理解三级实时报错定位与工程语义 Diff。",
      href: "/docs/workflows/modeling-and-diagnostics",
    },
    {
      tag: "AI",
      title: "MCP Server 与智能体协作",
      desc: "把 11 项确定性工程工具接进你的 AI 编程助手。",
      href: "/docs/ai-agents/mcp",
    },
    {
      tag: "下载",
      title: "下载中心",
      desc: "核对 VSIX 校验指纹或切换下载桌面端与 CLI。",
      href: "/download",
    },
  ],
  mcp: [
    {
      tag: "AI",
      title: "MCP Server 与智能体协作",
      desc: "逐项查看 11 个确定性工程工具与 4 项只读资源说明。",
      href: "/docs/ai-agents/mcp",
    },
    {
      tag: "协议",
      title: "跨宿主互操作协议总览",
      desc: "了解编辑诊断、任务运行、CI 报告与视图桥的开放标准。",
      href: "/docs/ai-agents/protocols",
    },
    {
      tag: "建模",
      title: "声明式建模与双锚定诊断",
      desc: "理解智能体读取的模型契约与变更影响对比机制。",
      href: "/docs/workflows/modeling-and-diagnostics",
    },
    {
      tag: "签核",
      title: "读懂结果、证据与人工签核",
      desc: "了解为什么自动化工具执行成功不自动代替人工责任签核。",
      href: "/docs/workflows/evidence-and-signoff",
    },
  ],
};

function selectSurface(id: SurfaceId, syncUrl = true) {
  activeSurface.value = id;
  if (syncUrl && typeof window !== "undefined") {
    try {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", id);
      window.history.replaceState(null, "", url.toString());
    } catch {
      // ignore invalid URL environments
    }
  }
}

async function copyText(key: string, text: string) {
  try {
    await navigator.clipboard.writeText(text);
    copiedKey.value = key;
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = "";
    }, 2000);
  } catch {
    copiedKey.value = "";
  }
}

onMounted(() => {
  try {
    const params = new URLSearchParams(window.location.search);
    const tab = params.get("tab") as SurfaceId | null;
    if (tab && VALID_SURFACES.includes(tab)) {
      activeSurface.value = tab;
    }

    const ua = navigator.userAgent || "";
    if (/windows/i.test(ua)) {
      studioOs.value = "windows";
      cliOs.value = "windows";
    } else if (/linux/i.test(ua) && !/android/i.test(ua)) {
      studioOs.value = "linux";
      cliOs.value = "unix";
    }
  } catch {
    // fallback to defaults
  }
});
</script>

<template>
  <div class="tx-qs">
    <header class="tx-qs-header">
      <h1>快速入门</h1>
      <p class="tx-qs-lead">欢迎使用 TexSys！请参照本指南，在你常用的工作环境中快速上手。</p>
    </header>

    <!-- Section 1: Surface Selector -->
    <section class="tx-qs-section" aria-labelledby="qs-choose-surface">
      <h2 id="qs-choose-surface" class="tx-qs-h2">选择工作环境</h2>

      <div class="tx-surface-grid" role="tablist" aria-label="选择 TexSys 工作环境">
        <button
          v-for="opt in surfaceOptions"
          :key="opt.id"
          type="button"
          role="tab"
          :aria-selected="activeSurface === opt.id"
          class="tx-surface-card"
          :class="{ active: activeSurface === opt.id }"
          @click="selectSurface(opt.id)"
        >
          <div class="tx-surface-top">
            <span class="tx-surface-icon" aria-hidden="true">
              <svg v-if="opt.id === 'studio'" viewBox="0 0 20 20">
                <rect
                  x="2.5"
                  y="3.5"
                  width="15"
                  height="11"
                  rx="1.5"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                />
                <path
                  d="M7 17.5h6M10 14.5v3"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                  stroke-linecap="round"
                />
              </svg>
              <svg v-else-if="opt.id === 'cli'" viewBox="0 0 20 20">
                <rect
                  x="2.5"
                  y="3.5"
                  width="15"
                  height="13"
                  rx="1.5"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                />
                <path
                  d="M6.2 8 8.8 10 6.2 12M10.4 12.2h3.4"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
              </svg>
              <svg v-else-if="opt.id === 'vscode'" viewBox="0 0 20 20">
                <path
                  d="M7.5 6 3.5 10l4 4M12.5 6l4 4-4 4M11 4.5 9 15.5"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
              </svg>
              <svg v-else viewBox="0 0 20 20">
                <circle
                  cx="5.2"
                  cy="10"
                  r="2.1"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                />
                <circle
                  cx="14.5"
                  cy="5.5"
                  r="2.1"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                />
                <circle
                  cx="14.5"
                  cy="14.5"
                  r="2.1"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                />
                <path
                  d="M7.2 9.1 12.5 6.4M7.2 10.9l5.3 2.7"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.4"
                  stroke-linecap="round"
                />
              </svg>
            </span>
            <span class="tx-surface-badge tx-mono-num">{{ opt.badge }}</span>
          </div>
          <span class="tx-surface-title">{{ opt.title }}</span>
          <span class="tx-surface-sub">{{ opt.subtitle }}</span>
        </button>
      </div>
    </section>

    <!-- Section 2: Download & Install Console -->
    <section class="tx-qs-section" aria-labelledby="qs-install">
      <h2 id="qs-install" class="tx-qs-h2">下载与安装</h2>

      <div class="tx-console">
        <div class="tx-console-bar" role="tablist" aria-label="切换工作环境">
          <button
            v-for="opt in surfaceOptions"
            :key="`bar1-${opt.id}`"
            type="button"
            role="tab"
            :aria-selected="activeSurface === opt.id"
            class="tx-console-tab"
            :class="{ active: activeSurface === opt.id }"
            @click="selectSurface(opt.id)"
          >
            {{ opt.title }}
          </button>
        </div>

        <!-- Studio Install -->
        <div v-if="activeSurface === 'studio'" class="tx-console-body">
          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">1</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                按你的操作系统获取独立桌面安装包（已内嵌便携式 Python 3.12，无需预先配置运行环境）：
              </p>

              <div class="tx-subtabs" role="tablist" aria-label="选择操作系统">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="studioOs === 'macos'"
                  class="tx-subtab"
                  :class="{ active: studioOs === 'macos' }"
                  @click="studioOs = 'macos'"
                >
                  macOS (Apple Silicon)
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="studioOs === 'windows'"
                  class="tx-subtab"
                  :class="{ active: studioOs === 'windows' }"
                  @click="studioOs = 'windows'"
                >
                  Windows (x64)
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="studioOs === 'linux'"
                  class="tx-subtab"
                  :class="{ active: studioOs === 'linux' }"
                  @click="studioOs = 'linux'"
                >
                  Linux (x64)
                </button>
              </div>

              <div class="tx-dl-card">
                <div class="tx-dl-info">
                  <div class="tx-dl-filename tx-mono-num">{{ activeStudioPlatform.filename }}</div>
                  <p class="tx-dl-meta">
                    {{ activeStudioPlatform.label }} · {{ activeStudioPlatform.sizeLabel }}
                  </p>
                </div>
                <a
                  :href="activeStudioPlatform.href"
                  target="_blank"
                  rel="noopener"
                  class="tx-primary-btn"
                >
                  下载桌面安装包 ↗
                </a>
              </div>

              <div v-if="studioOs === 'macos'" class="tx-step-sub">
                <p class="tx-step-p">
                  打开 <code>.dmg</code> 镜像，将
                  <code>Tex Studio.app</code> 拖入「应用程序（Applications）」。
                </p>
                <div class="tx-friendly-note">
                  <div class="tx-note-title">首次打开为什么会弹窗拦截？</div>
                  <p class="tx-note-text">
                    当前预览版安装包尚未启用 Apple 公证签名，macOS
                    第一次打开时可能提示无法验证开发者。执行下面这行命令解除系统隔离标记即可正常打开（安全且只需执行一次）：
                  </p>
                  <div class="tx-code-box">
                    <div class="tx-code-head">
                      <span>macOS 解除首次打开拦截</span>
                      <button
                        type="button"
                        class="tx-copy-btn"
                        @click="copyText('mac-quarantine', macQuarantineCmd)"
                      >
                        {{ copiedKey === "mac-quarantine" ? "已复制" : "复制命令" }}
                      </button>
                    </div>
                    <pre class="tx-code-pre"><code>{{ macQuarantineCmd }}</code></pre>
                  </div>
                </div>
              </div>

              <p v-else-if="studioOs === 'windows'" class="tx-step-p">
                解压 <code>.zip</code> 压缩包后，直接双击目录内的
                <code>tex-studio.exe</code> 启动桌面工作台。
              </p>

              <div v-else class="tx-code-box">
                <div class="tx-code-head">
                  <span>Linux 解压并运行</span>
                  <button
                    type="button"
                    class="tx-copy-btn"
                    @click="copyText('linux-tar', `tar -xzf ${activeStudioPlatform.filename}`)"
                  >
                    {{ copiedKey === "linux-tar" ? "已复制" : "复制命令" }}
                  </button>
                </div>
                <pre
                  class="tx-code-pre"
                ><code>tar -xzf {{ activeStudioPlatform.filename }}</code></pre>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">2</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                启动 <strong>Tex Studio</strong>，点击左上角
                <strong>「项目」</strong> 打开本地工程文件夹即可开始工作。如需离线包、Docker
                容器或从源码自行打包，见 <a href="/docs/setup/installation">进阶安装与源码构建</a>。
              </p>
            </div>
          </div>
        </div>

        <!-- CLI Install -->
        <div v-else-if="activeSurface === 'cli'" class="tx-console-body">
          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">1</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                无需克隆源码仓库，直接用对应平台的单行脚本安装 <code>texsys</code> 命令行：
              </p>

              <div class="tx-subtabs" role="tablist" aria-label="选择终端平台">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="cliOs === 'unix'"
                  class="tx-subtab"
                  :class="{ active: cliOs === 'unix' }"
                  @click="cliOs = 'unix'"
                >
                  macOS / Linux
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="cliOs === 'windows'"
                  class="tx-subtab"
                  :class="{ active: cliOs === 'windows' }"
                  @click="cliOs = 'windows'"
                >
                  Windows PowerShell
                </button>
              </div>

              <div v-if="cliOs === 'unix'" class="tx-step-sub">
                <div class="tx-code-box">
                  <div class="tx-code-head">
                    <span>macOS / Linux 单行安装</span>
                    <button
                      type="button"
                      class="tx-copy-btn"
                      @click="copyText('cli-unix', cliUnixInstall)"
                    >
                      {{ copiedKey === "cli-unix" ? "已复制" : "复制命令" }}
                    </button>
                  </div>
                  <pre class="tx-code-pre"><code>{{ cliUnixInstall }}</code></pre>
                </div>
                <p class="tx-step-hint">默认安装路径：<code>~/.local/bin/texsys</code>。</p>
              </div>

              <div v-else class="tx-step-sub">
                <div class="tx-code-box">
                  <div class="tx-code-head">
                    <span>Windows PowerShell 单行安装</span>
                    <button
                      type="button"
                      class="tx-copy-btn"
                      @click="copyText('cli-win', cliWinInstall)"
                    >
                      {{ copiedKey === "cli-win" ? "已复制" : "复制命令" }}
                    </button>
                  </div>
                  <pre class="tx-code-pre"><code>{{ cliWinInstall }}</code></pre>
                </div>
                <p class="tx-step-hint">
                  默认安装路径：<code>%LOCALAPPDATA%\TexSys\bin\texsys.cmd</code>。
                </p>
              </div>

              <div class="tx-collapse">
                <button
                  type="button"
                  class="tx-collapse-trigger"
                  :aria-expanded="showUvHint"
                  @click="showUvHint = !showUvHint"
                >
                  <span>{{
                    showUvHint ? "收起前置工具说明" : "还没安装 uv？点这里查看一行安装命令"
                  }}</span>
                  <span class="tx-mono-num">{{ showUvHint ? "−" : "+" }}</span>
                </button>
                <div v-if="showUvHint" class="tx-collapse-body">
                  <p class="tx-step-p">
                    安装脚本使用 <code>uv</code> 创建隔离的 Python 3.12 环境。若系统尚未安装
                    <code>uv</code>，先执行下面命令：
                  </p>
                  <div class="tx-code-box">
                    <div class="tx-code-head">
                      <span>{{
                        cliOs === "unix" ? "macOS / Linux 安装 uv" : "Windows 安装 uv"
                      }}</span>
                      <button
                        type="button"
                        class="tx-copy-btn"
                        @click="copyText('uv-install', cliOs === 'unix' ? uvUnixCmd : uvWinCmd)"
                      >
                        {{ copiedKey === "uv-install" ? "已复制" : "复制命令" }}
                      </button>
                    </div>
                    <pre
                      class="tx-code-pre"
                    ><code>{{ cliOs === "unix" ? uvUnixCmd : uvWinCmd }}</code></pre>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">2</span>
            <div class="tx-step-main">
              <p class="tx-step-p">打开新终端，确认版本输出：</p>
              <div class="tx-code-box">
                <div class="tx-code-head">
                  <span>验证命令行</span>
                  <button
                    type="button"
                    class="tx-copy-btn"
                    @click="copyText('cli-ver', 'texsys --version')"
                  >
                    {{ copiedKey === "cli-ver" ? "已复制" : "复制命令" }}
                  </button>
                </div>
                <pre class="tx-code-pre"><code>texsys --version
# 预期输出：texsys {{ manifest.version }}</code></pre>
              </div>
            </div>
          </div>
        </div>

        <!-- IDE Extensions Install -->
        <div v-else-if="activeSurface === 'vscode'" class="tx-console-body">
          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">1</span>
            <div class="tx-step-main">
              <p class="tx-step-p">选择你正在使用的编辑器或接入模式：</p>

              <div class="tx-subtabs" role="tablist" aria-label="选择编辑器">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="ideTarget === 'vscode'"
                  class="tx-subtab"
                  :class="{ active: ideTarget === 'vscode' }"
                  @click="ideTarget = 'vscode'"
                >
                  VS Code
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="ideTarget === 'antigravity'"
                  class="tx-subtab"
                  :class="{ active: ideTarget === 'antigravity' }"
                  @click="ideTarget = 'antigravity'"
                >
                  Antigravity IDE
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="ideTarget === 'zero-ext'"
                  class="tx-subtab"
                  :class="{ active: ideTarget === 'zero-ext' }"
                  @click="ideTarget = 'zero-ext'"
                >
                  零扩展模式
                </button>
              </div>

              <div v-if="ideTarget === 'vscode'" class="tx-step-sub">
                <div class="tx-dl-card">
                  <div class="tx-dl-info">
                    <div class="tx-dl-filename tx-mono-num">
                      {{ manifest.tracks.vscode.vsix.filename }}
                    </div>
                    <p class="tx-dl-meta">
                      {{ manifest.tracks.vscode.vsix.sizeLabel }} · 适用 VS Code 1.90 及以上版本
                    </p>
                  </div>
                  <a
                    :href="manifest.tracks.vscode.vsix.href"
                    :download="manifest.tracks.vscode.vsix.filename"
                    class="tx-primary-btn"
                  >
                    下载 VSIX 扩展
                  </a>
                </div>
                <div class="tx-code-box">
                  <div class="tx-code-head">
                    <span>命令行安装扩展</span>
                    <button
                      type="button"
                      class="tx-copy-btn"
                      @click="
                        copyText(
                          'vsix-cmd',
                          `code --install-extension ${manifest.tracks.vscode.vsix.filename}`,
                        )
                      "
                    >
                      {{ copiedKey === "vsix-cmd" ? "已复制" : "复制命令" }}
                    </button>
                  </div>
                  <pre
                    class="tx-code-pre"
                  ><code>code --install-extension {{ manifest.tracks.vscode.vsix.filename }}</code></pre>
                </div>
                <p class="tx-step-hint">
                  也可以按 <code>Cmd + Shift + X</code>（Windows/Linux 为
                  <code>Ctrl + Shift + X</code>）打开扩展侧栏 → 点击右上角 <code>···</code> →
                  选择「从 VSIX 安装...」。
                </p>
              </div>

              <div v-else-if="ideTarget === 'antigravity'" class="tx-step-sub">
                <div class="tx-dl-card">
                  <div class="tx-dl-info">
                    <div class="tx-dl-filename tx-mono-num">
                      {{ manifest.tracks.vscode.vsix.filename }}
                    </div>
                    <p class="tx-dl-meta">
                      {{ manifest.tracks.vscode.vsix.sizeLabel }} · 兼容 Antigravity IDE 扩展面板与
                      MCP 协议
                    </p>
                  </div>
                  <a
                    :href="manifest.tracks.vscode.vsix.href"
                    :download="manifest.tracks.vscode.vsix.filename"
                    class="tx-primary-btn"
                  >
                    下载 VSIX 扩展
                  </a>
                </div>
                <p class="tx-step-p">
                  在 <strong>Antigravity IDE</strong> 中按
                  <code>Cmd + Shift + X</code>（Windows/Linux 为
                  <code>Ctrl + Shift + X</code>）打开扩展侧栏，点击右上角 <code>···</code> →
                  选择「从 VSIX 安装...」，选中下载好的
                  <code>{{ manifest.tracks.vscode.vsix.filename }}</code
                  >；同时运行下方命令把 MCP 与任务配置一并写入工作区：
                </p>
                <div class="tx-code-box">
                  <div class="tx-code-head">
                    <span>为工作区同步标准任务与 MCP</span>
                    <button
                      type="button"
                      class="tx-copy-btn"
                      @click="copyText('agy-sync', 'texsys ide sync --vscode --mcp -p .')"
                    >
                      {{ copiedKey === "agy-sync" ? "已复制" : "复制命令" }}
                    </button>
                  </div>
                  <pre class="tx-code-pre"><code>texsys ide sync --vscode --mcp -p .</code></pre>
                </div>
              </div>

              <div v-else class="tx-step-sub">
                <p class="tx-step-p">
                  在受限环境或不想安装额外扩展时，只需在工程根目录运行下面一行命令，即可生成纯标准
                  <code>.vscode/tasks.json</code>、<code>launch.json</code> 与
                  <code>mcp.json</code>，开箱支持任务运行与原生「问题」面板跳转：
                </p>
                <div class="tx-code-box">
                  <div class="tx-code-head">
                    <span>零扩展生成工作区配置</span>
                    <button
                      type="button"
                      class="tx-copy-btn"
                      @click="copyText('zero-sync', 'texsys ide sync --vscode --mcp -p .')"
                    >
                      {{ copiedKey === "zero-sync" ? "已复制" : "复制命令" }}
                    </button>
                  </div>
                  <pre class="tx-code-pre"><code>texsys ide sync --vscode --mcp -p .</code></pre>
                </div>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">2</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                所有检查与 3D 预览都依赖本机 <code>texsys</code> 命令行内核。若本机尚未安装，点击
                <button type="button" class="tx-inline-switch" @click="selectSurface('cli')">
                  切到 texsys CLI
                </button>
                执行单行安装即可。
              </p>
            </div>
          </div>
        </div>

        <!-- MCP Install -->
        <div v-else class="tx-console-body">
          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">1</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                确认本机已安装 <code>texsys</code> 命令行（未安装可点击
                <button type="button" class="tx-inline-switch" @click="selectSurface('cli')">
                  切到 texsys CLI
                </button>
                按单行脚本安装）。
              </p>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">2</span>
            <div class="tx-step-main">
              <p class="tx-step-p">为当前工程启用标准 <code>stdio</code> MCP 服务：</p>

              <div class="tx-subtabs" role="tablist" aria-label="选择 MCP 配置方式">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="mcpMode === 'auto'"
                  class="tx-subtab"
                  :class="{ active: mcpMode === 'auto' }"
                  @click="mcpMode = 'auto'"
                >
                  自动生成配置（推荐）
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="mcpMode === 'manual'"
                  class="tx-subtab"
                  :class="{ active: mcpMode === 'manual' }"
                  @click="mcpMode = 'manual'"
                >
                  手动复制 JSON
                </button>
              </div>

              <div v-if="mcpMode === 'auto'" class="tx-step-sub">
                <div class="tx-code-box">
                  <div class="tx-code-head">
                    <span>自动写入 .vscode/mcp.json（不覆盖已有文件）</span>
                    <button
                      type="button"
                      class="tx-copy-btn"
                      @click="copyText('mcp-auto', 'texsys ide sync --vscode --mcp -p .')"
                    >
                      {{ copiedKey === "mcp-auto" ? "已复制" : "复制命令" }}
                    </button>
                  </div>
                  <pre class="tx-code-pre"><code>texsys ide sync --vscode --mcp -p .</code></pre>
                </div>
                <p class="tx-step-hint">
                  已安装 <code>texsys-vscode</code> 扩展的宿主会自动发现该服务。
                </p>
              </div>

              <div v-else class="tx-step-sub">
                <div class="tx-code-box">
                  <div class="tx-code-head">
                    <span>.vscode/mcp.json</span>
                    <button
                      type="button"
                      class="tx-copy-btn"
                      @click="copyText('mcp-json', manifest.tracks.mcp.mcpConfigJson)"
                    >
                      {{ copiedKey === "mcp-json" ? "已复制" : "复制 JSON" }}
                    </button>
                  </div>
                  <pre
                    class="tx-code-pre"
                  ><code>{{ manifest.tracks.mcp.mcpConfigJson }}</code></pre>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Section 3: First Project Console -->
    <section class="tx-qs-section" aria-labelledby="qs-first-project">
      <h2 id="qs-first-project" class="tx-qs-h2">运行第一个项目</h2>

      <div class="tx-console">
        <div class="tx-console-bar" role="tablist" aria-label="切换工作环境">
          <button
            v-for="opt in surfaceOptions"
            :key="`bar2-${opt.id}`"
            type="button"
            role="tab"
            :aria-selected="activeSurface === opt.id"
            class="tx-console-tab"
            :class="{ active: activeSurface === opt.id }"
            @click="selectSurface(opt.id)"
          >
            {{ opt.title }}
          </button>
        </div>

        <!-- Studio Walkthrough -->
        <div v-if="activeSurface === 'studio'" class="tx-console-body">
          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">1</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                <strong>打开一个本地工程</strong>：在 Tex Studio 点击左上角
                <strong>「项目」</strong>
                打开你的工程文件夹。若刚装好桌面端、手头还没有现成项目，可展开下方「获取官方完整示例」，或者已装
                CLI 时 5 秒建一个最小项目：
              </p>
              <div class="tx-code-box">
                <div class="tx-code-head">
                  <span>5 秒创建一个最小双泵示例（可选）</span>
                  <button
                    type="button"
                    class="tx-copy-btn"
                    @click="copyText('studio-init', `${minimalInitCmd}\n${minimalSdlCmd}`)"
                  >
                    {{ copiedKey === "studio-init" ? "已复制" : "复制命令" }}
                  </button>
                </div>
                <pre class="tx-code-pre"><code>{{ minimalInitCmd }}
{{ minimalSdlCmd }}</code></pre>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">2</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                <strong>对照工作台四个常用区域</strong>（鼠标悬停或点击下方数字圆点可高亮查看）：
              </p>
              <AnnotatedShot
                src="/showcase/studio-workbench-real.webp"
                alt="Tex Studio 工作台主界面分区标注：文件栏、双栏编辑与视图、问题面板与文件属性"
                title="Tex Studio · 工作台界面分区"
                :pins="workbenchPins"
              />
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">3</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                <strong>改一处参数，亲眼看诊断反馈</strong>：打开
                <code>src/system.sdl.json</code>，试着修改一个数值或把水泵端口的
                <code>"kind"</code> 从 <code>"water"</code> 改成 <code>"power"</code> 并保存（<code
                  >Cmd + S</code
                >
                / <code>Ctrl + S</code>）。底部「问题」面板会立刻定位到错误行与设备；按
                <code>Cmd + Shift + D</code>
                打开「运行与验证」可随时复查，或在「源代码管理」核对红绿行级差异。
              </p>
              <AnnotatedShot
                src="/showcase/studio-editor-real.webp"
                alt="Tex Studio 中编辑 src/system.sdl.json 源文件：参数数值、来源状态标注与保存按钮"
                title="Tex Studio · 编辑 src/system.sdl.json"
                :pins="editorPins"
              />

              <div class="tx-collapse">
                <button
                  type="button"
                  class="tx-collapse-trigger"
                  :aria-expanded="showSourceRepo"
                  @click="showSourceRepo = !showSourceRepo"
                >
                  <span>{{
                    showSourceRepo
                      ? "收起官方完整示例仓库指引"
                      : "想体验暖通冷站出图与 GB300 3D 智算机房？获取官方完整示例"
                  }}</span>
                  <span class="tx-mono-num">{{ showSourceRepo ? "−" : "+" }}</span>
                </button>
                <div v-if="showSourceRepo" class="tx-collapse-body">
                  <p class="tx-step-p">
                    浅克隆官方仓库后，直接用 Tex Studio 打开
                    <code>examples/hvac-dynamic-station</code> 或
                    <code>examples/nvidia-gb300-ai-factory</code>：
                  </p>
                  <div class="tx-code-box">
                    <div class="tx-code-head">
                      <span>获取官方示例仓库</span>
                      <button
                        type="button"
                        class="tx-copy-btn"
                        @click="
                          copyText(
                            'clone-examples',
                            `git clone --depth 1 --branch v${manifest.version} https://github.com/IndenScale/texsys.git`,
                          )
                        "
                      >
                        {{ copiedKey === "clone-examples" ? "已复制" : "复制命令" }}
                      </button>
                    </div>
                    <pre
                      class="tx-code-pre"
                    ><code>git clone --depth 1 --branch v{{ manifest.version }} https://github.com/IndenScale/texsys.git</code></pre>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- CLI Walkthrough -->
        <div v-else-if="activeSurface === 'cli'" class="tx-console-body">
          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">1</span>
            <div class="tx-step-main">
              <p class="tx-step-p"><strong>5 秒零克隆新建最小项目</strong>：</p>
              <div class="tx-code-box">
                <div class="tx-code-head">
                  <span>初始化标准工程骨架</span>
                  <button
                    type="button"
                    class="tx-copy-btn"
                    @click="copyText('cli-step1', minimalInitCmd)"
                  >
                    {{ copiedKey === "cli-step1" ? "已复制" : "复制命令" }}
                  </button>
                </div>
                <pre class="tx-code-pre"><code>{{ minimalInitCmd }}</code></pre>
              </div>
              <div class="tx-output-box">
                <div class="tx-output-label">预期输出（生成 4 个职责分明的目录与清单）</div>
                <pre class="tx-output-pre"><code>Initialized project: .../my-first-station
  created texsys.toml
  created src/
  created assets/
  created build/
  created .gitignore</code></pre>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">2</span>
            <div class="tx-step-main">
              <p class="tx-step-p"><strong>写入一个两泵串联的最小系统模型</strong>：</p>
              <div class="tx-code-box">
                <div class="tx-code-head">
                  <span>写入 src/system.sdl.json</span>
                  <button
                    type="button"
                    class="tx-copy-btn"
                    @click="copyText('cli-step2', minimalSdlCmd)"
                  >
                    {{ copiedKey === "cli-step2" ? "已复制" : "复制命令" }}
                  </button>
                </div>
                <pre class="tx-code-pre"><code>{{ minimalSdlCmd }}</code></pre>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">3</span>
            <div class="tx-step-main">
              <p class="tx-step-p"><strong>运行首次工程检查</strong>：</p>
              <div class="tx-code-box">
                <div class="tx-code-head">
                  <span>运行检查</span>
                  <button
                    type="button"
                    class="tx-copy-btn"
                    @click="copyText('cli-step3', 'texsys check')"
                  >
                    {{ copiedKey === "cli-step3" ? "已复制" : "复制命令" }}
                  </button>
                </div>
                <pre class="tx-code-pre"><code>texsys check</code></pre>
              </div>
              <div class="tx-output-box">
                <div class="tx-output-label">预期输出（退出码 0，模型自洽）</div>
                <pre class="tx-output-pre"><code>Status: pass
Files: 1</code></pre>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">4</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                <strong>亲手试一次“错接必拦”</strong>：把 <code>src/system.sdl.json</code> 里
                <code>inlet</code> 的 <code>"kind": "water"</code> 改成
                <code>"kind": "power"</code>（模拟电口错接到水口），再运行
                <code>texsys check</code>：
              </p>
              <div class="tx-output-box tx-output-fail">
                <div class="tx-output-label">预期报错（退出码 1，精准定位到文件与错接对象）</div>
                <pre class="tx-output-pre"><code>Status: fail
Files: 1
src/system.sdl.json: fail L005: Port kinds differ: water vs power [TwoPumpLoop.connections[0]]</code></pre>
              </div>
              <p class="tx-step-hint">
                改回 <code>"water"</code> 后重跑 <code>texsys check</code> 即恢复
                <code>Status: pass</code>。想体验同源冷站出图与 GB300 3D 避障布线，可查看
                <a href="/docs/domains/hvac">暖通冷站实战</a> 或
                <a href="/docs/domains/aidc">AIDC 智算中心实战</a>。
              </p>
            </div>
          </div>
        </div>

        <!-- IDE Extensions Walkthrough -->
        <div v-else-if="activeSurface === 'vscode'" class="tx-console-body">
          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">1</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                <strong>打开一个工程文件夹</strong
                >：在编辑器中打开本地项目，或在集成终端执行下方命令快速生成一个最小双泵工程后打开
                <code>my-first-station</code>：
              </p>
              <div class="tx-code-box">
                <div class="tx-code-head">
                  <span>创建最小双泵示例</span>
                  <button
                    type="button"
                    class="tx-copy-btn"
                    @click="copyText('vsc-init', `${minimalInitCmd}\n${minimalSdlCmd}`)"
                  >
                    {{ copiedKey === "vsc-init" ? "已复制" : "复制命令" }}
                  </button>
                </div>
                <pre class="tx-code-pre"><code>{{ minimalInitCmd }}
{{ minimalSdlCmd }}</code></pre>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">2</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                <strong>同步任务与 MCP 配置</strong>：按 <code>Cmd + Shift + P</code>（Windows/Linux
                为 <code>Ctrl + Shift + P</code>），运行
                <code>Texsys: Sync VS Code Tasks, Launch &amp; MCP Configs</code
                >（零扩展模式下直接在终端运行 <code>texsys ide sync --vscode --mcp -p .</code>）。
              </p>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">3</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                <strong>体验实时错接定位</strong>：打开 <code>src/system.sdl.json</code>，把
                <code>Pump</code> 里 <code>inlet</code> 的 <code>"kind"</code> 从
                <code>"water"</code> 改成
                <code>"power"</code>
                并保存。编辑器立刻标出红色波浪线，「问题（Problems）」面板精确指出：
                <code>L005: Port kinds differ: water vs power [TwoPumpLoop.connections[0]]</code
                >；改回 <code>"water"</code> 保存即可消除告警。
              </p>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">4</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                <strong>侧栏预览 3D、图纸与布局</strong>：在完整工程中右键任意
                <code>.usda</code>、<code>.svg</code> 或 <code>.placement.json</code> 文件选择
                <strong>Open With...</strong>，即可直接打开交互式 3D 视口或可视化布局编辑器。
              </p>
            </div>
          </div>
        </div>

        <!-- MCP Walkthrough -->
        <div v-else class="tx-console-body">
          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">1</span>
            <div class="tx-step-main">
              <p class="tx-step-p">
                打开已启用 MCP 的工程目录，在 Antigravity IDE、VS Code 或 Claude Code
                对话框中复制试试这 3 条入门指令：
              </p>

              <div class="tx-prompt-list">
                <div v-for="item in starterPrompts" :key="item.key" class="tx-prompt-card">
                  <div class="tx-prompt-head">
                    <span class="tx-prompt-label">{{ item.label }}</span>
                    <button
                      type="button"
                      class="tx-copy-btn"
                      @click="copyText(item.key, item.text)"
                    >
                      {{ copiedKey === item.key ? "已复制" : "复制指令" }}
                    </button>
                  </div>
                  <p class="tx-prompt-text">{{ item.text }}</p>
                </div>
              </div>
            </div>
          </div>

          <div class="tx-console-step">
            <span class="tx-step-circle tx-mono-num">2</span>
            <div class="tx-step-main">
              <div class="tx-friendly-note">
                <div class="tx-note-title">为什么可以放心让 AI 协助改图？</div>
                <p class="tx-note-text">
                  智能体不能跳过检查直接偷改数据：所有修改都必须先经过变更预览生成校验摘要，再写入普通文本源文件并在
                  <code>git diff</code>
                  中接受审查；工具调用成功只代表算例跑完，最终的工程签核责任始终留在你手里。
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Section 4: Shortcuts & Core Commands Console -->
    <section class="tx-qs-section" aria-labelledby="qs-shortcuts">
      <h2 id="qs-shortcuts" class="tx-qs-h2">快捷键与常用命令</h2>

      <div class="tx-console">
        <div class="tx-console-bar" role="tablist" aria-label="切换工作环境">
          <button
            v-for="opt in surfaceOptions"
            :key="`bar3-${opt.id}`"
            type="button"
            role="tab"
            :aria-selected="activeSurface === opt.id"
            class="tx-console-tab"
            :class="{ active: activeSurface === opt.id }"
            @click="selectSurface(opt.id)"
          >
            {{ opt.title }}
          </button>
        </div>

        <div class="tx-table-wrap">
          <table class="tx-qs-table">
            <thead>
              <tr>
                <th>快捷键 / 命令</th>
                <th>用途说明</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in shortcutsBySurface[activeSurface]" :key="row.command">
                <td class="tx-cmd-cell">
                  <code>{{ row.command }}</code>
                </td>
                <td>{{ row.desc }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- Troubleshooting Collapsible -->
    <section class="tx-qs-section" aria-label="常见起步排查">
      <div class="tx-collapse">
        <button
          type="button"
          class="tx-collapse-trigger"
          :aria-expanded="showTroubleshoot"
          @click="showTroubleshoot = !showTroubleshoot"
        >
          <span>{{ showTroubleshoot ? "收起常见起步排查" : "遇到问题？常见起步排查" }}</span>
          <span class="tx-mono-num">{{ showTroubleshoot ? "−" : "+" }}</span>
        </button>
        <div v-if="showTroubleshoot" class="tx-collapse-body">
          <div class="tx-trouble-list">
            <div class="tx-trouble-item">
              <div class="tx-trouble-q">终端提示 <code>texsys: command not found</code></div>
              <p class="tx-trouble-a">
                先重新打开一个终端窗口；如仍提示未找到，说明安装目录尚未加入
                <code>PATH</code>。macOS / Linux 执行
                <code>export PATH="$HOME/.local/bin:$PATH"</code>，Windows 请将
                <code>%LOCALAPPDATA%\TexSys\bin</code> 加入用户环境变量。
              </p>
            </div>
            <div class="tx-trouble-item">
              <div class="tx-trouble-q">macOS 提示“无法打开 Tex Studio，因为无法验证开发者”</div>
              <p class="tx-trouble-a">
                当前预览版尚未启用 Apple 公证签名。拖入「应用程序」后在终端运行一次
                <code>xattr -dr com.apple.quarantine "/Applications/Tex Studio.app"</code>
                即可正常启动。
              </p>
            </div>
            <div class="tx-trouble-item">
              <div class="tx-trouble-q">单行安装脚本提示缺少 <code>uv</code></div>
              <p class="tx-trouble-a">
                先在终端安装 <code>uv</code>（macOS/Linux 运行
                <code>curl -LsSf https://astral.sh/uv/install.sh | sh</code>），再重新执行
                <code>texsys</code> 安装脚本；也可参考
                <a href="/docs/setup/installation">进阶安装与源码构建</a>。
              </p>
            </div>
            <div class="tx-trouble-item">
              <div class="tx-trouble-q">
                执行 <code>texsys check</code> 报错找不到 <code>texsys.toml</code>
              </div>
              <p class="tx-trouble-a">
                请确认当前位于包含 <code>texsys.toml</code> 的工程根目录，或通过
                <code>-p &lt;项目目录&gt;</code> 显式传入工程路径；空白目录可先运行
                <code>texsys init</code> 初始化骨架。
              </p>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Section 5: Additional Resources -->
    <section class="tx-qs-section" aria-labelledby="qs-next">
      <h2 id="qs-next" class="tx-qs-h2">延伸资源</h2>

      <div class="tx-next-grid">
        <a
          v-for="card in resourcesBySurface[activeSurface]"
          :key="card.href"
          :href="card.href"
          class="tx-next-card"
        >
          <span class="tx-next-tag">{{ card.tag }}</span>
          <h3 class="tx-next-title">{{ card.title }}</h3>
          <p class="tx-next-desc">{{ card.desc }}</p>
        </a>
      </div>
    </section>
  </div>
</template>

<style scoped>
.tx-qs {
  color: var(--vp-c-text-1);
}

.tx-qs-header {
  margin-bottom: 28px;
}

.tx-qs-header h1 {
  margin: 0 0 10px;
  font-size: 36px;
  line-height: 1.24;
  letter-spacing: -0.025em;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-qs-lead {
  margin: 0;
  font-size: 15.5px;
  line-height: 1.65;
  font-weight: 400;
  color: var(--vp-c-text-2);
}

.tx-qs-section {
  margin-bottom: 36px;
}

.tx-qs-h2 {
  margin: 0 0 16px;
  padding: 0;
  border: 0;
  font-size: 22px;
  line-height: 1.32;
  letter-spacing: -0.02em;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

/* 4 Surface Cards */
.tx-surface-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 12px;
}

@media (min-width: 640px) {
  .tx-surface-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (min-width: 900px) {
  .tx-surface-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

.tx-surface-card {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  padding: 16px 16px 18px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--tx-console-card-bg);
  text-align: left;
  cursor: pointer;
  overflow: hidden;
  transition:
    border-color 140ms var(--tx-ease-standard),
    background-color 140ms var(--tx-ease-standard);
}

.tx-surface-card:hover {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-bg);
}

.tx-surface-card.active {
  border-color: var(--tx-card-active-border);
  background: var(--tx-card-active-bg);
}

.tx-surface-card.active::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 3px;
  background: var(--tx-card-active-bar);
}

.tx-surface-top {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 16px;
}

.tx-surface-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 6px;
  border: 1px solid var(--vp-c-divider);
  background: var(--vp-c-bg);
  color: var(--vp-c-text-2);
}

.tx-surface-icon svg {
  width: 17px;
  height: 17px;
}

.tx-surface-card.active .tx-surface-icon {
  color: var(--vp-c-brand-1);
  border-color: var(--tx-brand-badge-border);
}

.tx-surface-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--vp-c-divider);
  background: var(--vp-c-bg);
  color: var(--vp-c-text-2);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.tx-surface-title {
  font-size: 15.5px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--vp-c-text-1);
  margin-bottom: 3px;
}

.tx-surface-sub {
  font-size: 12.5px;
  font-weight: 400;
  line-height: 1.45;
  color: var(--vp-c-text-2);
}

/* Unified Console Panel with Synchronized Top Tab Bar */
.tx-console {
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--tx-console-card-bg);
  overflow: hidden;
}

.tx-console-bar {
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 0 12px;
  background: var(--tx-console-bar-bg);
  border-bottom: 1px solid var(--vp-c-divider);
  overflow-x: auto;
  scrollbar-width: none;
}

.tx-console-bar::-webkit-scrollbar {
  display: none;
}

.tx-console-tab {
  position: relative;
  padding: 11px 14px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--vp-c-text-2);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color 120ms var(--tx-ease-standard),
    border-color 120ms var(--tx-ease-standard);
}

.tx-console-tab:hover {
  color: var(--vp-c-text-1);
}

.tx-console-tab.active {
  color: var(--vp-c-text-1);
  border-bottom-color: var(--tx-card-active-bar);
}

.tx-console-body {
  padding: 20px 22px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.tx-console-step {
  display: flex;
  align-items: flex-start;
  gap: 14px;
}

.tx-step-circle {
  flex-shrink: 0;
  width: 24px;
  height: 24px;
  margin-top: 1px;
  border-radius: 999px;
  background: var(--tx-step-circle-bg);
  color: var(--tx-step-circle-ink);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.tx-step-main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tx-step-sub {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tx-subtabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  border-bottom: 1px solid var(--vp-c-divider);
}

.tx-subtab {
  padding: 7px 12px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--vp-c-text-2);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition:
    color 120ms var(--tx-ease-standard),
    border-color 120ms var(--tx-ease-standard);
}

.tx-subtab:hover {
  color: var(--vp-c-text-1);
}

.tx-subtab.active {
  color: var(--vp-c-brand-1);
  border-bottom-color: var(--vp-c-brand-1);
}

.tx-dl-card {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 16px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--tx-brand-border);
  background: var(--vp-c-brand-soft);
}

.tx-dl-info {
  min-width: 0;
}

.tx-dl-filename {
  font-size: 14px;
  font-weight: 600;
  color: var(--vp-c-text-1);
  word-break: break-all;
}

.tx-dl-meta {
  margin: 4px 0 0;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--vp-c-text-2);
}

.tx-primary-btn {
  display: inline-flex;
  align-items: center;
  height: 34px;
  padding: 0 15px;
  border-radius: var(--tx-radius-control);
  background: var(--vp-c-brand-1);
  color: var(--tx-btn-primary-ink);
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  white-space: nowrap;
}

.tx-primary-btn:hover {
  background: var(--vp-c-brand-2);
  color: var(--tx-btn-primary-ink);
}

.tx-step-p {
  margin: 0;
  font-size: 14.5px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}

.tx-step-p strong {
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-step-hint {
  margin: 0;
  font-size: 13px;
  line-height: 1.58;
  color: var(--vp-c-text-2);
}

.tx-inline-switch {
  padding: 0 2px;
  border: 0;
  background: transparent;
  color: var(--vp-c-brand-1);
  font-size: inherit;
  font-weight: 500;
  text-decoration: underline;
  text-underline-offset: 3px;
  cursor: pointer;
}

.tx-friendly-note {
  padding: 14px 16px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tx-note-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-note-text {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.62;
  color: var(--vp-c-text-2);
}

.tx-code-box {
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  overflow: hidden;
}

.tx-code-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 14px;
  background: var(--vp-c-bg-alt);
  border-bottom: 1px solid var(--vp-c-divider);
  font-size: 12px;
  font-weight: 500;
  color: var(--vp-c-text-2);
}

.tx-copy-btn {
  padding: 3px 10px;
  border-radius: var(--tx-radius-control);
  border: 1px solid var(--tx-control-border);
  background: var(--tx-control-bg);
  color: var(--vp-c-text-1);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.tx-copy-btn:hover {
  border-color: var(--vp-c-brand-1);
  color: var(--vp-c-brand-1);
}

.tx-code-pre {
  margin: 0;
  padding: 12px 16px;
  background: var(--tx-surface-dark);
  color: #e4edf2;
  font-family: var(--tx-font-mono);
  font-size: 12.5px;
  line-height: 1.65;
  overflow-x: auto;
}

.tx-output-box {
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
  overflow: hidden;
}

.tx-output-fail {
  border-color: var(--tx-danger);
}

.tx-output-label {
  padding: 7px 14px;
  font-size: 12px;
  font-weight: 500;
  color: var(--vp-c-text-2);
  border-bottom: 1px solid var(--vp-c-divider);
}

.tx-output-fail .tx-output-label {
  color: var(--vp-c-danger-1);
  background: var(--vp-c-danger-soft);
}

.tx-output-pre {
  margin: 0;
  padding: 10px 14px;
  font-family: var(--tx-font-mono);
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--vp-c-text-1);
  overflow-x: auto;
}

.tx-collapse {
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
  overflow: hidden;
}

.tx-collapse-trigger {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 14px;
  border: 0;
  background: transparent;
  color: var(--vp-c-text-1);
  font-size: 13.5px;
  font-weight: 500;
  text-align: left;
  cursor: pointer;
}

.tx-collapse-trigger:hover {
  color: var(--vp-c-brand-1);
}

.tx-collapse-body {
  padding: 0 14px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tx-prompt-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tx-prompt-card {
  padding: 13px 15px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
}

.tx-prompt-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
}

.tx-prompt-label {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--vp-c-brand-1);
}

.tx-prompt-text {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--vp-c-text-1);
}

/* Shortcuts Table inside Console */
.tx-table-wrap {
  overflow-x: auto;
}

.tx-qs-table {
  display: table;
  width: 100%;
  margin: 0;
  border-collapse: collapse;
}

.tx-qs-table th,
.tx-qs-table td {
  padding: 11px 18px;
  border: 0;
  border-bottom: 1px solid var(--vp-c-divider);
  text-align: left;
  font-size: 13.5px;
  line-height: 1.55;
}

.tx-qs-table th {
  font-size: 12px;
  font-weight: 600;
  color: var(--vp-c-text-3);
  background: transparent;
}

.tx-qs-table tr:nth-child(2n) {
  background: transparent;
}

.tx-qs-table tr:last-child td {
  border-bottom: 0;
}

.tx-cmd-cell {
  white-space: nowrap;
}

/* Next Resource Cards */
.tx-next-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 12px;
}

@media (min-width: 640px) {
  .tx-next-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.tx-next-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 16px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--tx-console-card-bg);
  text-decoration: none;
  transition:
    border-color 120ms var(--tx-ease-standard),
    background-color 120ms var(--tx-ease-standard);
}

.tx-next-card:hover {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-bg);
}

.tx-next-tag {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--vp-c-brand-1);
}

.tx-next-title {
  margin: 0;
  padding: 0;
  border: 0;
  font-size: 15.5px;
  font-weight: 600;
  line-height: 1.38;
  color: var(--vp-c-text-1);
}

.tx-next-card:hover .tx-next-title {
  color: var(--vp-c-brand-1);
}

.tx-next-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.58;
  color: var(--vp-c-text-2);
}

.tx-trouble-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 4px;
}

.tx-trouble-item {
  padding-top: 10px;
  border-top: 1px solid var(--vp-c-divider);
}

.tx-trouble-item:first-child {
  padding-top: 0;
  border-top: 0;
}

.tx-trouble-q {
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--vp-c-text-1);
  margin-bottom: 4px;
}

.tx-trouble-a {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--vp-c-text-2);
}
</style>
