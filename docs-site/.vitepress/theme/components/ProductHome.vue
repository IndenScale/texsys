<script setup lang="ts">
import { computed, ref } from "vue";
import manifest from "../../data/release-manifest.json";

type ModeId = "studio" | "vscode" | "cli" | "mcp";

const activeMode = ref<ModeId>("studio");

interface PreviewTab {
  id: ModeId;
  label: string;
  tag: string;
  title: string;
  summary: string;
  highlights: string[];
  command: string;
  outputLines: string[];
  actionHref: string;
  actionLabel: string;
}

const studioCodeLines = [
  { num: "01", text: "{", kind: "muted" },
  { num: "02", text: '  "project": "nvidia-gb300",', kind: "normal" },
  { num: "03", text: '  "spec": "gb50174-2017@0.1.0",', kind: "accent" },
  { num: "04", text: '  "pdk": "aidc-vendor-pdk@0.1.0",', kind: "accent" },
  { num: "05", text: '  "racks": 32,', kind: "normal" },
  { num: "06", text: '  "kw_per_rack": 142,', kind: "normal" },
  { num: "07", text: '  "cooling": "direct-liquid",', kind: "normal" },
  { num: "08", text: '  "cdus": 6,', kind: "normal" },
  { num: "09", text: '  "max_pue": 1.20,', kind: "normal" },
  { num: "10", text: '  "max_dp_kpa": 160', kind: "normal" },
  { num: "11", text: "}", kind: "muted" },
];

const studioWorkspaceFiles = [
  "src/aidc.intent.json",
  "src/system.sdl.json",
  "texsys.lock",
  "build/usd/hall.usda",
  "build/drawings/sheets/M-101.svg",
];

const previewTabs: PreviewTab[] = [
  {
    id: "studio",
    label: "Tex Studio 桌面端",
    tag: "独立桌面端 · 免装 Python",
    title: "同源编辑、3D OpenUSD 场景与 Run & Verify 一体化工作台",
    summary:
      "在本地桌面窗口编辑 SDL/布局源文件、审查 Git diff，并排打开 3D OpenUSD（含 CAE 热流色标）、A3 SVG 工程图、机柜立面规划与 Run & Verify 证据面板。",
    highlights: [
      "内嵌便携式 Python 3.12 运行时（macOS .dmg 免装环境）",
      "源码、3D OpenUSD 场景图元与 A3 图纸双向坐标锚定",
      "集成 Git Diff 审查与工作区 Run & Verify 任务签核闭环",
    ],
    command: "uv run --locked texsys studio -p examples/hvac-dynamic-station",
    outputLines: [
      "[studio] sidecar initialized (protocol=v1, workspace=hvac-dynamic-station)",
      "[explorer] src/system.sdl.json | src/hvac.json | build/drawings/sheets/",
      "[run-and-verify] discovered 4 tasks from texsys.toml & .vscode/launch.json",
      "[view] 3D OpenUSD + CAE overlay active | clickable prim -> source span",
    ],
    actionHref: "/products/studio",
    actionLabel: "了解 Tex Studio",
  },
  {
    id: "vscode",
    label: "VS Code / Antigravity 扩展",
    tag: "LSP 3.17 · ViewBridge",
    title: "不换编辑器，直接把工程诊断、任务与 3D 预览带进现有 IDE",
    summary:
      "极薄协议扩展 texsys-vscode 对接无界面内核，提供 Tier 1/2/3 双锚定诊断、PEX 裕量 InlayHint、原生任务目录（TaskProvider），以及跨宿主 ViewBridge 视图。",
    highlights: [
      "Tier 1 编辑即时校验、Tier 2 保存规则检查、Tier 3 全量构建与 PEX",
      "PEX 管长、压降与裕量内联 InlayHint 直接标注在 SDL 字段旁",
      "单文件 659 KB .vsix 开箱安装，兼容 VS Code >= 1.90 与 Antigravity IDE",
    ],
    command: "code --install-extension texsys-vscode-0.1.1.vsix",
    outputLines: [
      "[lsp] texsys lsp attached (Tier 1 edit / Tier 2 save / Tier 3 build+PEX)",
      "[inlay] pipe_row_01 -> PEX extracted len=120.3 m, dp=124.0 kPa (within budget)",
      "[sim] CAND-0167 trajectory & conservation checks written -> build/sysda/",
      "[viewbridge] texsys.artifactPreview & texsys.layoutEditor ready",
    ],
    actionHref: "/products/vscode",
    actionLabel: "获取 VSIX 扩展",
  },
  {
    id: "cli",
    label: "texsys CLI & CI",
    tag: "Headless Kernel · SARIF",
    title: "可脚本化、可重跑的无界面编译、PEX 提取、双循环综合与 CI 门禁",
    summary:
      "脱离桌面环境独立运行：按锁同步依赖、执行形式检查与领域 DRC、提取三维路由寄生参数，并导出 SARIF 2.1.0、JUnit XML 与语义差异报告。",
    highlights: [
      "四态工程退出码（0 通过 / 1 指标不满足 / 2 输入或执行错误 / 3 信息不足无法判定）",
      "TPM 内容寻址包管理器支持只读静态 Registry 校验与锁定同步",
      "原生导出 GitHub Code Scanning SARIF 2.1.0 与 JUnit XML 门禁报告",
    ],
    command:
      "uv run --locked texsys sysda synthesize examples/nvidia-gb300-ai-factory/src/aidc.intent.json --top-k 8",
    outputLines: [
      "[fast-loop] 192 candidates evaluated (4-column 32x26m hall, 32x GB300 NVL72)",
      "[pex] 0 AABB collisions | orthogonal A* routing -> recommended-routing.json",
      "[slow-loop] top-8 promoted to coupled co-sim & fault ride-through check",
      "[signoff] CAND-0143 passed | PUE=1.1577 | exit=0 (pass)",
    ],
    actionHref: "/products/cli",
    actionLabel: "查看 CLI 能力",
  },
  {
    id: "mcp",
    label: "AI 智能体（MCP）",
    tag: "JSON-RPC 2.0 stdio",
    title: "让 AI 智能体通过确定性协议读取工程状态、预览变更并触发验证",
    summary:
      "内置标准 stdio MCP Server（texsys mcp），向 Antigravity IDE、Claude Code、VS Code 与 Tex Studio 智能体暴露 11 个工具与 4 项只读资源，受同一锁文件与签核红线约束。",
    highlights: [
      "一条 texsys ide sync --vscode --mcp 命令自动生成标准配置",
      "变更必须携带 plan digest + Git Diff 预览 + 确定性重编校验",
      "严格保留人工工程签核边界，工具执行不替代责任人签署",
    ],
    command: "uv run --locked texsys ide sync --vscode --mcp -p examples/minimal",
    outputLines: [
      "[mcp] tools/list: texsys_project_info, texsys_diagnostics, texsys_design_plan,",
      "                  texsys_design_apply, texsys_pex_status, texsys_sysda...",
      "[policy] edits require plan digest + git diff + deterministic check",
      "[guard] tool execution != engineering acceptance (human sign-off preserved)",
    ],
    actionHref: "/docs/ai-agents/mcp",
    actionLabel: "接入 MCP 指南",
  },
];

const currentTab = computed(
  () => previewTabs.find((tab) => tab.id === activeMode.value) ?? previewTabs[0],
);

const productCards = [
  {
    id: "studio",
    badge: "桌面工作台",
    title: "Tex Studio",
    desc: "本地桌面窗口整合文件浏览器、Git Diff、3D OpenUSD + CAE 色标、可编辑布局器与机柜规划。",
    href: "/products/studio",
    cta: "探索桌面端",
  },
  {
    id: "vscode",
    badge: "IDE 扩展 · 659 KB",
    title: "VS Code / Antigravity 扩展",
    desc: "安装即可用的 texsys-vscode 扩展包，或用 texsys ide sync 零扩展生成标准任务与配置。",
    href: "/products/vscode",
    cta: "安装与下载",
  },
  {
    id: "cli",
    badge: "无界面内核",
    title: "texsys CLI & OCI 容器",
    desc: "覆盖依赖锁定、形式检查、PEX 提取、FMI 2.0 联仿、双循环综合与 GitHub Actions 门禁。",
    href: "/products/cli",
    cta: "查看命令行",
  },
  {
    id: "pdk",
    badge: "能力套件 · PDK",
    title: "能力包与厂商参考 PDK",
    desc: "23 个官方能力包与 12 族公开资料标定 AIDC 多视图 PDK（LEF + Symbol + Liberty .lib）。",
    href: "/docs/packages/overview",
    cta: "浏览能力包",
  },
];

const evidenceCases = [
  {
    plate: "CASE 01 · 数据驱动算例",
    title: "韶关万卡 407 机房（4FZ7）",
    metrics: [
      { value: "132 台", label: "机柜（含 72 台 56 kW 液冷）" },
      { value: "4.09 MW", label: "实测 IT 总负荷" },
      { value: "6,355 根", label: "1,757 条路由综合布线" },
      { value: "648 组", label: "双循环综合评估候选" },
    ],
    note: "边界说明：原表无暖通管网，6 台 CDU 与 A/B 液冷管网为参数化补配；用于验证同源 USD / A3 图 / 清册 / 双循环签核闭环。",
    href: "/docs/domains/aidc",
  },
  {
    plate: "CASE 02 · 厂商公开 PDK 算例",
    title: "NVIDIA GB300 NVL72 AI Factory",
    metrics: [
      { value: "12 族", label: "全视图厂商公开参考 PDK" },
      { value: "32 柜", label: "142 kW 液冷超节点集群" },
      { value: "192 组", label: "4 立柱场地避障 P&R 评估" },
      { value: "1.1577", label: "CAND-0143 签核方案 PUE" },
    ],
    note: "边界说明：参数取自公开参考架构与产品手册（标注 calibrated-reference），越界严格返回 indeterminate。",
    href: "/docs/domains/aidc",
  },
  {
    plate: "CASE 03 · 规范数字规则包",
    title: "GB 50174-2017 数字化校核",
    metrics: [
      { value: "242 / 242", label: "正文条款可执行检查" },
      { value: "93 / 93", label: "附录 A 分级表项覆盖" },
      { value: "555 项", label: "正文与附录规则条目总计" },
      { value: "LVS", label: "电/水物理与原理网表对账" },
    ],
    note: "边界说明：条文覆盖不等于全项目自动签字验收；具体工程签核仍需对应现场资料与责任人审查。",
    href: "/docs/packages/gb50174",
  },
];
</script>

<template>
  <div class="tx-home">
    <!-- Single-focal-point Centered Hero + Wide Interactive Product Showcase -->
    <section class="tx-hero">
      <div class="tx-hero-inner">
        <div class="tx-hero-copy">
          <p class="tx-hero-eyebrow">
            <span class="tx-eyebrow-dot" aria-hidden="true"></span>
            <span class="tx-mono-num">{{ manifest.channel }} · v{{ manifest.version }}</span>
            <span class="tx-eyebrow-sep" aria-hidden="true">·</span>
            <span>System Design Automation（系统设计自动化）</span>
          </p>

          <h1 class="tx-hero-title">
            让复杂物理系统的开发与验证，<br />
            像软件一样确定。
          </h1>

          <p class="tx-hero-subtitle">
            <strong>TexSys</strong> 把声明式系统模型（SDL /
            IR）、三维布局与寄生提取（PEX）、物理协同仿真与规范校核统一为可版本化、可重跑的工程工作流。
          </p>

          <div class="tx-hero-actions">
            <a href="/download" class="tx-btn-primary">立即下载 TexSys</a>
            <a href="/docs/" class="tx-btn-secondary">快速入门</a>
            <a href="/docs/workflows/modeling-and-diagnostics" class="tx-btn-ghost">功能特性 →</a>
          </div>
        </div>

        <!-- Wide Interactive Product Workbench Window -->
        <div class="tx-workbench-frame">
          <div class="tx-frame-bar">
            <div class="tx-frame-dots" aria-hidden="true">
              <span></span>
              <span></span>
              <span></span>
            </div>

            <div class="tx-frame-tabs" role="tablist" aria-label="TexSys 四种使用形态">
              <button
                v-for="tab in previewTabs"
                :key="tab.id"
                type="button"
                role="tab"
                :aria-selected="activeMode === tab.id"
                class="tx-frame-tab"
                :class="{ active: activeMode === tab.id }"
                @click="activeMode = tab.id"
              >
                {{ tab.label }}
              </button>
            </div>

            <a :href="currentTab.actionHref" class="tx-frame-link">
              {{ currentTab.actionLabel }} →
            </a>
          </div>

          <!-- Studio Mode: Real 3D OpenUSD Render + Declarative SDL Source -->
          <div v-if="activeMode === 'studio'" class="tx-frame-panel" role="tabpanel">
            <div class="tx-studio-grid">
              <div class="tx-studio-sidebar">
                <div class="tx-code-header">
                  <span class="tx-mono-num">aidc.intent.json</span>
                  <span class="tx-code-badge">{{ currentTab.tag }}</span>
                </div>
                <div class="tx-code-lines">
                  <div
                    v-for="line in studioCodeLines"
                    :key="line.num"
                    class="tx-code-line"
                    :class="line.kind"
                  >
                    <span class="tx-line-num tx-mono-num">{{ line.num }}</span>
                    <span class="tx-line-text tx-mono-num">{{ line.text }}</span>
                  </div>
                </div>
                <div class="tx-explorer-strip">
                  <div class="tx-explorer-title">同源产出路径</div>
                  <ul class="tx-explorer-list">
                    <li v-for="file in studioWorkspaceFiles" :key="file" class="tx-mono-num">
                      {{ file }}
                    </li>
                  </ul>
                </div>
              </div>

              <div class="tx-studio-viewport">
                <div class="tx-viewport-bar">
                  <span class="tx-viewport-label">
                    OpenUSD 3D · 12 族厂商 PDK · 液冷管网与母线路由
                  </span>
                  <span class="tx-viewport-status tx-mono-num">0 碰撞 · PUE 1.1577</span>
                </div>
                <div class="tx-viewport-canvas">
                  <img
                    src="/showcase/aidc-hall-pdk.webp"
                    width="1440"
                    height="810"
                    alt="NVIDIA GB300 AI Factory 3D OpenUSD 工程场景"
                    class="tx-viewport-img"
                  />
                </div>
              </div>
            </div>

            <div class="tx-workbench-status">
              <span class="tx-status-left">
                <span class="tx-status-dot" aria-hidden="true"></span>
                <span class="tx-mono-num"
                  >exit=0 (pass) · PEX len=120.3 m · dp=124.0 kPa · GB 50174 242/242
                  条款可执行</span
                >
              </span>
              <code class="tx-status-cmd">$ {{ currentTab.command }}</code>
            </div>
          </div>

          <!-- Non-studio modes: Structured narrative + command trace -->
          <div v-else class="tx-frame-panel tx-alt-panel" role="tabpanel">
            <div class="tx-alt-grid">
              <div class="tx-alt-copy">
                <span class="tx-meta-tag">{{ currentTab.tag }}</span>
                <h2 class="tx-switcher-title">{{ currentTab.title }}</h2>
                <p class="tx-switcher-desc">{{ currentTab.summary }}</p>
                <ul class="tx-highlight-list">
                  <li v-for="item in currentTab.highlights" :key="item">{{ item }}</li>
                </ul>
                <a :href="currentTab.actionHref" class="tx-alt-cta"
                  >{{ currentTab.actionLabel }} →</a
                >
              </div>

              <div class="tx-terminal">
                <div class="tx-terminal-head">
                  <span class="tx-term-label">确定性执行输出</span>
                  <span class="tx-term-hint tx-mono-num">uv / stdio / shell</span>
                </div>
                <pre class="tx-terminal-cmd"><code>$ {{ currentTab.command }}</code></pre>
                <div class="tx-terminal-out">
                  <div v-for="(line, idx) in currentTab.outputLines" :key="idx" class="tx-out-line">
                    {{ line }}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <p class="tx-hero-footnote">
          当前阶段说明：处于 <code>v0.1.1 Preview</code>；SDL 采用 JSON
          交换子集，公开算例使用参考或概念数据，测试通过不自动替代真实工程签核。
        </p>
      </div>
    </section>

    <!-- Product Matrix -->
    <section class="tx-section tx-section-alt">
      <div class="tx-section-inner">
        <div class="tx-section-head">
          <span class="tx-fig-label">FIG. 00 · 产品形态</span>
          <h2>一套工程内核，四种对等入口</h2>
          <p>
            一套内核、多端一致：无论工程师在 Tex Studio 桌面端、VS Code / Antigravity IDE、终端 CI
            还是通过 AI 智能体操作，所有诊断、构建、PEX 提取与退出码保持严格等价。
          </p>
        </div>

        <div class="tx-card-grid">
          <a
            v-for="card in productCards"
            :key="card.title"
            :href="card.href"
            class="tx-product-card"
          >
            <div class="tx-card-head">
              <span class="tx-card-icon" aria-hidden="true">
                <svg v-if="card.id === 'studio'" viewBox="0 0 20 20">
                  <rect
                    x="2.5"
                    y="3.5"
                    width="15"
                    height="11.5"
                    rx="1.5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                  />
                  <path
                    d="M7 17.5h6M10 15v2.5M6.5 3.5V15"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                  />
                </svg>
                <svg v-else-if="card.id === 'vscode'" viewBox="0 0 20 20">
                  <path
                    d="M7 6 3 10l4 4M13 6l4 4-4 4M11 4.5 9 15.5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
                <svg v-else-if="card.id === 'cli'" viewBox="0 0 20 20">
                  <rect
                    x="2.5"
                    y="3.5"
                    width="15"
                    height="13"
                    rx="1.5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                  />
                  <path
                    d="M6 8l2.5 2L6 12M10 12h4"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
                <svg v-else viewBox="0 0 20 20">
                  <path
                    d="M10 2.5 16.5 6.2v7.6L10 17.5l-6.5-3.7V6.2z"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linejoin="round"
                  />
                  <path
                    d="M3.5 6.2 10 10l6.5-3.8M10 10v7.5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linejoin="round"
                  />
                </svg>
              </span>
              <span class="tx-card-badge">{{ card.badge }}</span>
            </div>
            <h3>{{ card.title }}</h3>
            <p>{{ card.desc }}</p>
            <span class="tx-card-cta">{{ card.cta }} →</span>
          </a>
        </div>
      </div>
    </section>

    <!-- VS Code-Style Alternating 2-Column Visual Engineering Showcases -->
    <section class="tx-section">
      <div class="tx-section-inner">
        <div class="tx-showcase-row">
          <div class="tx-showcase-copy">
            <span class="tx-fig-label">FIG. 01 · 三维布局与 PEX 反注</span>
            <h2>物理路径直接回写约束方程</h2>
            <p>
              声明式布局与路由解算器在三维柱网空间中执行 AABB 碰撞避障与正交 A*
              布线，并将真实管长、弯头局部阻损与母线电阻通过 PEX 反注写回系统模型与规范判定。
            </p>
            <a href="/docs/workflows/pex-and-simulation" class="tx-card-cta">
              查看 PEX 与联仿工作流 →
            </a>
          </div>
          <figure class="tx-showcase-figure">
            <img
              src="/showcase/aidc-hall-cabling.webp"
              width="1440"
              height="810"
              alt="AIDC 机房综合布线与液冷母线三维避障路由模型"
              loading="lazy"
            />
            <figcaption class="tx-mono-num">
              CASE · 韶关 407 机房（132 台机柜 · 4.09 MW · 6,355 根路由零碰撞）
            </figcaption>
          </figure>
        </div>

        <div class="tx-showcase-row tx-showcase-reverse">
          <figure class="tx-showcase-figure tx-reverse-media">
            <img
              src="/showcase/aidc-hall-thermal.webp"
              width="1440"
              height="810"
              alt="机房冷热负荷与液冷温升响应热场白模渲染"
              loading="lazy"
            />
            <figcaption class="tx-mono-num">
              SOLVER · SciPy / OpenModelica / FMI 2.0 · 648 组候选快筛选与慢循环复核
            </figcaption>
          </figure>
          <div class="tx-showcase-copy tx-reverse-copy">
            <span class="tx-fig-label">FIG. 02 · 物理协同仿真与双循环综合</span>
            <h2>从概念优选到故障穿越验证</h2>
            <p>
              快循环评估大规模参数组合与路由代价，慢循环将候选推进水力—热—电耦合协同仿真与 CDU
              停机故障穿越；参数超出标定边界时严格返回 indeterminate。
            </p>
            <a href="/docs/workflows/evidence-and-signoff" class="tx-card-cta">
              查看双循环与签核文档 →
            </a>
          </div>
        </div>
      </div>
    </section>

    <!-- Compilation Feedback Loop Diagram -->
    <section class="tx-section tx-section-alt">
      <div class="tx-section-inner">
        <div class="tx-section-head">
          <span class="tx-fig-label">FIG. 03 · 工程反馈闭环</span>
          <h2>从声明式源码到可核验的同源产物</h2>
          <p>
            取消手工抄表与“改图漏改表”的串行断点：修改源输入后，通过 Git diff
            审查差异，并触发局部或全量确定性重编译。
          </p>
        </div>

        <div class="tx-diagram-box">
          <svg
            viewBox="0 0 1120 248"
            class="tx-loop-svg"
            role="img"
            aria-label="TexSys 工程编译与反注闭环图"
          >
            <defs>
              <marker
                id="tx-arrow"
                viewBox="0 0 10 10"
                refX="8"
                refY="5"
                markerWidth="6"
                markerHeight="6"
                orient="auto-start-reverse"
              >
                <path d="M 1 1 L 9 5 L 1 9 z" style="fill: var(--tx-svg-accent-stroke)" />
              </marker>
              <marker
                id="tx-arrow-amber"
                viewBox="0 0 10 10"
                refX="8"
                refY="5"
                markerWidth="6"
                markerHeight="6"
                orient="auto-start-reverse"
              >
                <path d="M 1 1 L 9 5 L 1 9 z" style="fill: var(--tx-svg-amber)" />
              </marker>
            </defs>

            <!-- Nodes (each width=196, internal padding >= 14 on each side) -->
            <g class="tx-node">
              <rect
                x="10"
                y="34"
                width="196"
                height="94"
                rx="6"
                style="fill: var(--tx-svg-card-bg); stroke: var(--tx-svg-card-stroke)"
              />
              <text x="24" y="61" font-size="11.5" style="fill: var(--tx-svg-accent-text)">
                01 · SSOT 源输入
              </text>
              <text x="24" y="86" font-size="13.5" style="fill: var(--tx-svg-text-1)">
                SDL / Placement / Intent
              </text>
              <text x="24" y="109" font-size="11" style="fill: var(--tx-svg-text-2)">
                Git Diff · 文本原生
              </text>
            </g>

            <g class="tx-node">
              <rect
                x="236"
                y="34"
                width="196"
                height="94"
                rx="6"
                style="fill: var(--tx-svg-card-bg); stroke: var(--tx-svg-card-stroke)"
              />
              <text x="250" y="61" font-size="11.5" style="fill: var(--tx-svg-accent-text)">
                02 · 依赖与规范锁
              </text>
              <text x="250" y="86" font-size="13.5" style="fill: var(--tx-svg-text-1)">
                texsys.lock + PDK
              </text>
              <text x="250" y="109" font-size="11" style="fill: var(--tx-svg-text-2)">
                LEF / Symbol / .lib / FMU
              </text>
            </g>

            <g class="tx-node">
              <rect
                x="462"
                y="34"
                width="196"
                height="94"
                rx="6"
                style="fill: var(--tx-svg-accent-bg); stroke: var(--tx-svg-accent-stroke)"
              />
              <text x="476" y="61" font-size="11.5" style="fill: var(--tx-svg-accent-text)">
                03 · 提取与双循环求解
              </text>
              <text x="476" y="86" font-size="13.5" style="fill: var(--tx-svg-text-1)">
                LVS / PEX / 联仿综合
              </text>
              <text x="476" y="109" font-size="11" style="fill: var(--tx-svg-text-2)">
                SciPy · OpenModelica · FMI
              </text>
            </g>

            <g class="tx-node">
              <rect
                x="688"
                y="34"
                width="196"
                height="94"
                rx="6"
                style="fill: var(--tx-svg-card-bg); stroke: var(--tx-svg-card-stroke)"
              />
              <text x="702" y="61" font-size="11.5" style="fill: var(--tx-svg-accent-text)">
                04 · 同源编译产物
              </text>
              <text x="702" y="86" font-size="13" style="fill: var(--tx-svg-text-1)">
                USD / A3 图 / BOM / DXF
              </text>
              <text x="702" y="109" font-size="11" style="fill: var(--tx-svg-text-2)">
                SARIF 2.1.0 · SHA-256
              </text>
            </g>

            <g class="tx-node">
              <rect
                x="914"
                y="34"
                width="196"
                height="94"
                rx="6"
                style="fill: var(--tx-svg-card-bg); stroke: var(--tx-svg-card-stroke)"
              />
              <text x="928" y="61" font-size="11.5" style="fill: var(--tx-svg-accent-text)">
                05 · 证据与签核
              </text>
              <text x="928" y="86" font-size="13" style="fill: var(--tx-svg-text-1)">
                四态退出码 + 人工审查
              </text>
              <text x="928" y="109" font-size="11" style="fill: var(--tx-svg-text-2)">
                0 / 1 / 2 / 3 · 不转移责任
              </text>
            </g>

            <!-- Forward arrows -->
            <line
              x1="206"
              y1="81"
              x2="232"
              y2="81"
              stroke-width="1.5"
              style="stroke: var(--tx-svg-accent-stroke)"
              marker-end="url(#tx-arrow)"
            />
            <line
              x1="432"
              y1="81"
              x2="458"
              y2="81"
              stroke-width="1.5"
              style="stroke: var(--tx-svg-accent-stroke)"
              marker-end="url(#tx-arrow)"
            />
            <line
              x1="658"
              y1="81"
              x2="684"
              y2="81"
              stroke-width="1.5"
              style="stroke: var(--tx-svg-accent-stroke)"
              marker-end="url(#tx-arrow)"
            />
            <line
              x1="884"
              y1="81"
              x2="910"
              y2="81"
              stroke-width="1.5"
              style="stroke: var(--tx-svg-accent-stroke)"
              marker-end="url(#tx-arrow)"
            />

            <!-- PEX Back-annotation return loop -->
            <path
              d="M 560 128 L 560 196 L 108 196 L 108 134"
              fill="none"
              stroke-width="1.5"
              stroke-dasharray="5 4"
              style="stroke: var(--tx-svg-amber)"
              marker-end="url(#tx-arrow-amber)"
            />
            <!-- Solid surface mask so dashed return line never shows behind the amber label -->
            <rect
              x="124"
              y="180"
              width="420"
              height="32"
              rx="4"
              style="fill: var(--tx-svg-surface)"
            />
            <rect
              x="124"
              y="180"
              width="420"
              height="32"
              rx="4"
              stroke-opacity="0.45"
              style="fill: var(--tx-svg-amber-bg); stroke: var(--tx-svg-amber)"
            />
            <text
              x="334"
              y="200"
              text-anchor="middle"
              font-size="11.5"
              style="fill: var(--tx-svg-amber-text)"
            >
              PEX 寄生参数反注（管长 / 压降 / 线阻 → 更新约束与判定）
            </text>
          </svg>
        </div>
      </div>
    </section>

    <!-- Empirical Benchmark Cases -->
    <section class="tx-section">
      <div class="tx-section-inner">
        <div class="tx-section-head">
          <span class="tx-fig-label">FIG. 04 · 实证算例与边界</span>
          <h2>在真实规模智算中心与国标规范中持续验证</h2>
          <p>
            每一项指标均对应仓库中的可执行构建与校验脚本，并明确区分“算例边界”与“现实工程交付签核”。
          </p>
        </div>

        <div class="tx-case-grid">
          <div v-for="c in evidenceCases" :key="c.title" class="tx-case-card">
            <div class="tx-case-plate">{{ c.plate }}</div>
            <h3>{{ c.title }}</h3>
            <div class="tx-metric-grid">
              <div v-for="m in c.metrics" :key="m.label" class="tx-metric">
                <div class="tx-metric-val tx-mono-num">{{ m.value }}</div>
                <div class="tx-metric-label">{{ m.label }}</div>
              </div>
            </div>
            <p class="tx-case-note">{{ c.note }}</p>
            <a :href="c.href" class="tx-card-cta">查看算例复现路径 →</a>
          </div>
        </div>
      </div>
    </section>

    <!-- Movement Dual-Brand Bridge -->
    <section class="tx-section tx-movement-bridge">
      <div class="tx-section-inner">
        <div class="tx-bridge-card">
          <div class="tx-bridge-left">
            <div class="tx-bridge-brand">
              <img src="/brand/movement-mark.svg" alt="Movement." class="tx-bridge-logo" />
              <span class="tx-bridge-name">Movement. · 思想与方法层</span>
            </div>
            <h2>先理解背后的工程范式，再上手工具链</h2>
            <p>
              <strong>Movement.</strong>
              探讨“让复杂系统像软件一样被开发”的理论命题：设计空间与承诺层级、原理优先、PEX
              反注、工程证据适用性与变更控制塔。如果你刚接触这套方法，建议配合十五篇方法指南与宣言一同阅读。
            </p>
          </div>
          <div class="tx-bridge-actions">
            <a
              href="https://movement-engineering-20261111.hfu7565ytru.chatgpt.site/"
              target="_blank"
              rel="noopener"
              class="tx-btn-movement"
            >
              访问 Movement. 思想站 ↗
            </a>
            <a href="/docs/get-started/concepts" class="tx-btn-secondary">阅读核心概念与纪律</a>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.tx-home {
  color: var(--vp-c-text-1);
}

.tx-hero {
  padding: 64px 24px 72px;
  background: var(--tx-hero-bg);
  border-bottom: 1px solid var(--vp-c-divider);
}

.tx-hero-inner {
  max-width: 1280px;
  margin: 0 auto;
}

.tx-hero-copy {
  max-width: 780px;
  margin: 0 auto;
  text-align: center;
}

.tx-hero-eyebrow {
  display: inline-flex;
  flex-wrap: wrap;
  justify-content: center;
  align-items: center;
  gap: 8px;
  margin: 0 0 18px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--vp-c-text-2);
}

.tx-eyebrow-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--vp-c-brand-1);
}

.tx-eyebrow-sep {
  color: var(--vp-c-text-3);
}

.tx-hero-title {
  margin: 0 0 18px;
  font-size: clamp(36px, 4.4vw, 54px);
  line-height: 1.2;
  letter-spacing: -0.03em;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-hero-subtitle {
  margin: 0 auto 28px;
  max-width: 640px;
  font-size: 16px;
  line-height: 1.7;
  color: var(--vp-c-text-2);
}

.tx-hero-subtitle strong {
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-hero-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  align-items: center;
  gap: 12px;
}

.tx-btn-primary {
  display: inline-flex;
  align-items: center;
  height: 40px;
  padding: 0 20px;
  border-radius: var(--tx-radius-control);
  background: var(--vp-c-brand-1);
  color: var(--tx-btn-primary-ink);
  font-size: 14px;
  font-weight: 500;
  text-decoration: none;
  transition: background-color 140ms var(--tx-ease-standard);
}

.tx-btn-primary:hover {
  background: var(--vp-c-brand-2);
  color: var(--tx-btn-primary-ink);
}

.tx-btn-secondary {
  display: inline-flex;
  align-items: center;
  height: 40px;
  padding: 0 18px;
  border-radius: var(--tx-radius-control);
  border: 1px solid var(--tx-control-border);
  background: var(--tx-control-bg);
  color: var(--vp-c-text-1);
  font-size: 14px;
  font-weight: 500;
  text-decoration: none;
  transition: border-color 140ms var(--tx-ease-standard);
}

.tx-btn-secondary:hover {
  border-color: var(--vp-c-brand-1);
  color: var(--vp-c-brand-1);
}

.tx-btn-ghost {
  display: inline-flex;
  align-items: center;
  height: 40px;
  padding: 0 10px;
  font-size: 14px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  text-decoration: none;
}

.tx-btn-ghost:hover {
  color: var(--vp-c-brand-2);
}

/* Wide Interactive Product Workbench Showcase */
.tx-workbench-frame {
  max-width: 1280px;
  margin: 40px auto 0;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg);
  box-shadow: var(--tx-frame-shadow);
  overflow: hidden;
}

.tx-frame-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 44px;
  padding: 0 16px;
  background: var(--vp-c-bg-alt);
  border-bottom: 1px solid var(--vp-c-divider);
}

.tx-frame-dots {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.tx-frame-dots span {
  width: 9px;
  height: 9px;
  border-radius: 999px;
  background: var(--vp-c-border);
}

.tx-frame-tabs {
  display: flex;
  flex-wrap: wrap;
  align-items: stretch;
  gap: 4px;
}

.tx-frame-tab {
  height: 44px;
  padding: 0 12px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--vp-c-text-2);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition:
    color 120ms var(--tx-ease-standard),
    border-color 120ms var(--tx-ease-standard);
}

.tx-frame-tab:hover {
  color: var(--vp-c-text-1);
}

.tx-frame-tab.active {
  color: var(--vp-c-brand-1);
  border-bottom-color: var(--vp-c-brand-1);
}

.tx-frame-link {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  text-decoration: none;
  white-space: nowrap;
}

.tx-frame-link:hover {
  color: var(--vp-c-brand-2);
}

.tx-studio-grid {
  display: grid;
  grid-template-columns: 1fr;
}

@media (min-width: 960px) {
  .tx-studio-grid {
    grid-template-columns: 360px 1fr;
  }
}

.tx-studio-sidebar {
  display: flex;
  flex-direction: column;
  padding: 16px;
  background: var(--vp-c-bg);
  border-bottom: 1px solid var(--vp-c-divider);
}

@media (min-width: 960px) {
  .tx-studio-sidebar {
    border-bottom: 0;
    border-right: 1px solid var(--vp-c-divider);
  }
}

.tx-code-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 12px;
  color: var(--vp-c-text-1);
}

.tx-code-badge {
  font-family: var(--tx-font-mono);
  font-size: 11px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  padding: 2px 7px;
  border-radius: var(--tx-radius-control);
}

.tx-code-lines {
  padding: 12px;
  border-radius: var(--tx-radius-control);
  background: var(--vp-c-bg-alt);
  border: 1px solid var(--vp-c-divider);
  font-size: 11.5px;
  line-height: 1.6;
  overflow-x: auto;
}

.tx-code-line {
  display: flex;
  gap: 10px;
  white-space: pre;
}

.tx-line-num {
  color: var(--vp-c-text-3);
  user-select: none;
}

.tx-line-text {
  color: var(--vp-c-text-1);
}

.tx-code-line.muted .tx-line-text {
  color: var(--vp-c-text-3);
}

.tx-code-line.accent .tx-line-text {
  color: var(--vp-c-brand-1);
}

.tx-explorer-strip {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--vp-c-divider);
}

.tx-explorer-title {
  font-size: 11px;
  font-weight: 500;
  color: var(--vp-c-text-3);
  margin-bottom: 6px;
}

.tx-explorer-list {
  margin: 0;
  padding-left: 16px;
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}

.tx-studio-viewport {
  display: flex;
  flex-direction: column;
  background: #f5f7f8;
  overflow: hidden;
}

.tx-viewport-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  height: 34px;
  padding: 0 14px;
  background: var(--vp-c-bg-alt);
  border-bottom: 1px solid var(--vp-c-divider);
  font-size: 11.5px;
  font-weight: 500;
}

.tx-viewport-label {
  color: var(--vp-c-text-2);
}

.tx-viewport-status {
  color: var(--vp-c-brand-1);
  white-space: nowrap;
}

.tx-viewport-canvas {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f5f7f8;
}

.tx-viewport-img {
  width: 100%;
  height: auto;
  display: block;
  object-fit: cover;
}

.tx-workbench-status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 16px;
  background: var(--vp-c-bg-alt);
  border-top: 1px solid var(--vp-c-divider);
  font-size: 12px;
  color: var(--vp-c-text-2);
}

.tx-status-left {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.tx-status-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--vp-c-brand-1);
}

.tx-status-cmd {
  font-family: var(--tx-font-mono);
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: var(--tx-radius-control);
  background: var(--vp-c-bg);
  border: 1px solid var(--vp-c-divider);
  color: var(--vp-c-brand-1);
}

.tx-alt-panel {
  padding: 24px;
}

.tx-alt-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 24px;
  align-items: start;
}

@media (min-width: 960px) {
  .tx-alt-grid {
    grid-template-columns: 0.95fr 1.05fr;
    gap: 28px;
  }
}

.tx-meta-tag {
  display: inline-block;
  font-family: var(--tx-font-mono);
  font-size: 11px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  padding: 2px 8px;
  border-radius: var(--tx-radius-control);
  margin-bottom: 10px;
}

.tx-switcher-title {
  margin: 0 0 10px;
  font-size: 21px;
  line-height: 1.38;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-switcher-desc {
  margin: 0 0 14px;
  font-size: 14px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}

.tx-highlight-list {
  margin: 0 0 18px;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.75;
  color: var(--vp-c-text-2);
}

.tx-alt-cta {
  font-size: 13px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  text-decoration: none;
}

.tx-terminal {
  border-radius: var(--tx-radius-card);
  background: var(--tx-surface-dark);
  color: #dbe4ea;
  border: 1px solid var(--vp-c-border);
  overflow: hidden;
}

.tx-terminal-head {
  display: flex;
  justify-content: space-between;
  padding: 8px 14px;
  background: #131922;
  border-bottom: 1px solid rgba(208, 224, 234, 0.14);
  font-size: 11.5px;
  color: #9fb0bc;
}

.tx-terminal-cmd {
  margin: 0;
  padding: 12px 14px;
  font-family: var(--tx-font-mono);
  font-size: 12px;
  line-height: 1.55;
  color: #2ec4b6;
  overflow-x: auto;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.tx-terminal-out {
  padding: 12px 14px 14px;
  font-family: var(--tx-font-mono);
  font-size: 11.5px;
  line-height: 1.65;
  color: #cbd5dd;
}

.tx-out-line {
  white-space: pre-wrap;
  word-break: break-word;
}

.tx-hero-footnote {
  margin: 16px auto 0;
  max-width: 780px;
  text-align: center;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--vp-c-text-3);
}

/* Sections */
.tx-section {
  padding: 84px 24px;
}

.tx-section-alt {
  background: var(--vp-c-bg-alt);
  border-top: 1px solid var(--vp-c-divider);
  border-bottom: 1px solid var(--vp-c-divider);
}

.tx-section-inner {
  max-width: 1280px;
  margin: 0 auto;
}

.tx-section-head {
  max-width: 680px;
  margin-bottom: 36px;
}

.tx-fig-label {
  display: inline-block;
  font-family: var(--tx-font-mono);
  font-size: 11.5px;
  font-weight: 500;
  letter-spacing: 0.06em;
  color: var(--vp-c-brand-1);
  margin-bottom: 8px;
}

.tx-section-head h2 {
  margin: 0 0 10px;
  font-size: 30px;
  line-height: 1.28;
  font-weight: 600;
  letter-spacing: -0.025em;
  color: var(--vp-c-text-1);
}

.tx-section-head p {
  margin: 0;
  font-size: 14.5px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}

.tx-card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 16px;
}

.tx-product-card {
  display: flex;
  flex-direction: column;
  padding: 22px;
  background: var(--vp-c-bg);
  border: 1px solid var(--vp-c-border);
  border-radius: var(--tx-radius-card);
  text-decoration: none;
  transition:
    border-color 140ms var(--tx-ease-standard),
    transform 140ms var(--tx-ease-standard);
}

.tx-product-card:hover {
  border-color: var(--vp-c-brand-1);
  transform: translateY(-2px);
}

.tx-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 14px;
}

.tx-card-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  color: var(--vp-c-text-2);
  transition: color 140ms var(--tx-ease-standard);
}

.tx-card-icon svg {
  width: 20px;
  height: 20px;
  display: block;
}

.tx-product-card:hover .tx-card-icon {
  color: var(--vp-c-brand-1);
}

.tx-card-badge {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  padding: 2px 8px;
  border-radius: var(--tx-radius-control);
}

.tx-product-card h3 {
  margin: 0 0 8px;
  font-size: 17px;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-product-card p {
  margin: 0 0 16px;
  flex: 1;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--vp-c-text-2);
}

.tx-card-cta {
  font-size: 13px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  text-decoration: none;
}

/* Asymmetric 2-Column 3D Clay Render Showcases */
.tx-showcase-row {
  display: grid;
  grid-template-columns: 1fr;
  gap: 28px;
  align-items: center;
}

.tx-showcase-row + .tx-showcase-row {
  margin-top: 68px;
  padding-top: 68px;
  border-top: 1px solid var(--vp-c-divider);
}

@media (min-width: 960px) {
  .tx-showcase-row {
    grid-template-columns: 360px 1fr;
    gap: 48px;
  }

  .tx-showcase-reverse {
    grid-template-columns: 1fr 360px;
  }
}

.tx-showcase-copy h2 {
  margin: 0 0 12px;
  font-size: 28px;
  line-height: 1.3;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--vp-c-text-1);
}

.tx-showcase-copy p {
  margin: 0 0 18px;
  font-size: 14.5px;
  line-height: 1.7;
  color: var(--vp-c-text-2);
}

.tx-showcase-figure {
  margin: 0;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
  overflow: hidden;
}

.tx-showcase-figure img {
  width: 100%;
  height: auto;
  display: block;
}

.tx-showcase-figure figcaption {
  padding: 10px 16px;
  border-top: 1px solid var(--vp-c-divider);
  font-size: 11.5px;
  color: var(--vp-c-text-2);
  background: var(--vp-c-bg-alt);
}

/* Feedback loop SVG */
.tx-diagram-box {
  background: var(--tx-svg-surface);
  border: 1px solid var(--vp-c-border);
  border-radius: var(--tx-radius-card);
  padding: 20px;
  overflow-x: auto;
}

.tx-loop-svg {
  width: 100%;
  min-width: 760px;
  height: auto;
  display: block;
}

/* Benchmark grid */
.tx-case-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 18px;
}

.tx-case-card {
  display: flex;
  flex-direction: column;
  padding: 22px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg);
}

.tx-case-plate {
  font-family: var(--tx-font-mono);
  font-size: 11px;
  color: var(--vp-c-text-3);
  margin-bottom: 6px;
}

.tx-case-card h3 {
  margin: 0 0 16px;
  font-size: 17px;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-metric-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  padding: 14px;
  border-radius: var(--tx-radius-control);
  background: var(--vp-c-bg-alt);
  margin-bottom: 14px;
}

.tx-metric-val {
  font-size: 20px;
  font-weight: 600;
  color: var(--vp-c-brand-1);
}

.tx-metric-label {
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--vp-c-text-3);
}

.tx-case-note {
  margin: 0 0 14px;
  flex: 1;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--vp-c-text-2);
}

/* Movement Dual-Brand Bridge */
.tx-movement-bridge {
  border-top: 1px solid var(--vp-c-divider);
  background: var(--vp-c-bg-alt);
}

.tx-bridge-card {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 28px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--tx-movement-border);
  background: var(--vp-c-bg);
}

.tx-bridge-left {
  max-width: 620px;
}

.tx-bridge-brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.tx-bridge-logo {
  width: 22px;
  height: 22px;
}

.tx-bridge-name {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--tx-movement-accent);
}

.tx-bridge-left h2 {
  margin: 0 0 8px;
  font-size: 21px;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-bridge-left p {
  margin: 0;
  font-size: 14px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}

.tx-bridge-left strong {
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-bridge-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.tx-btn-movement {
  display: inline-flex;
  align-items: center;
  height: 40px;
  padding: 0 18px;
  border-radius: var(--tx-radius-control);
  background: var(--tx-movement-blue);
  color: #ffffff;
  font-size: 13.5px;
  font-weight: 500;
  text-decoration: none;
}

.tx-btn-movement:hover {
  opacity: 0.92;
  color: #ffffff;
}
</style>
