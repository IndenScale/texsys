export type DocsTopicId =
  | "getting-started"
  | "git"
  | "architecture"
  | "library"
  | "composition"
  | "build"
  | "workbench";

export type DocsSectionBlock = {
  sectionName: string;
  paragraphs: string[];
  bullets?: string[];
  code?: string;
  note?: string;
};

export type DocsArticleLocale = {
  category: string;
  name: string;
  lead: string;
  blocks: DocsSectionBlock[];
};

export type DocsTopic = {
  id: DocsTopicId;
  icon: string;
  zh: DocsArticleLocale;
  en: DocsArticleLocale;
};

export const STUDIO_DOCS_TOPICS: DocsTopic[] = [
  {
    id: "getting-started",
    icon: "sparkles",
    zh: {
      category: "入门指南",
      name: "快速开始与工作区",
      lead: "了解如何打开本地文件夹、克隆 Git 工程仓库或从零初始化一个标准 Texsys 工程。",
      blocks: [
        {
          sectionName: "打开或初始化工程",
          paragraphs: [
            "Tex Studio 既可以直接浏览和编辑任意本地目录，也可以自动识别工作区中的 Texsys 工程（包含 texsys.toml 清单文件）。当工作区包含多个子工程时，侧栏顶部的项目选择器会自动激活默认项目并支持一键切换。",
          ],
          bullets: [
            "打开本地目录：点击「打开文件夹」或使用快捷键选择工作区根目录。",
            "克隆远程仓库：点击「克隆仓库」，输入 Git URL 并选择目标目录，克隆完成后自动打开。",
            "初始化新工程：打开普通目录后，可在母版库或项目组成侧栏一键点击「初始化 Texsys 项目」，或在终端运行下方命令。",
          ],
          code: "texsys init\ntexsys check\ntexsys build",
        },
        {
          sectionName: "标准目录布局",
          paragraphs: [
            "所有权威设计源均为纯文本文件，天然适配 Git 差异审查与自动化构建；派生交付物统一输出到 build/ 目录。",
          ],
          bullets: [
            "texsys.toml — 项目清单、构建目标与依赖声明",
            "texsys.lock — 精确锁定的依赖摘要，保证跨环境可复现",
            "src/system.sdl.json — 系统拓扑入口（组件、实例、端口与连接）",
            "src/library/ — 项目级可复用母版库（modules / cells / devices）",
            "src/*.placement.json — 与拓扑解耦的物理布局源文件",
            "build/ — 同源编译生成的三维场景（OpenUSD）、SVG 工程图、清册与检查报告",
          ],
        },
      ],
    },
    en: {
      category: "Getting Started",
      name: "Quick Start & Workspaces",
      lead: "Learn how to open a local folder, clone a Git repository, or initialize a standard Texsys engineering project.",
      blocks: [
        {
          sectionName: "Open or Initialize a Project",
          paragraphs: [
            "Tex Studio opens any local folder for editing and automatically discovers Texsys projects containing a texsys.toml manifest. When a workspace holds multiple subprojects, the top project selector activates the default project and lets you switch in one click.",
          ],
          bullets: [
            "Open local folder: click Open Folder to select a workspace directory.",
            "Clone remote repository: click Clone Repository, enter a Git URL, pick a destination folder, and Tex Studio opens it automatically.",
            "Initialize new project: in any regular folder, click Initialize Texsys Project from the sidebar or run the CLI commands below.",
          ],
          code: "texsys init\ntexsys check\ntexsys build",
        },
        {
          sectionName: "Standard Project Layout",
          paragraphs: [
            "All authoritative design sources are plain text files suitable for Git diff review and deterministic builds; derived deliverables are published to build/.",
          ],
          bullets: [
            "texsys.toml — Project manifest, build targets, and dependencies",
            "texsys.lock — Locked dependency digests for reproducible builds",
            "src/system.sdl.json — System topology entry (components, instances, ports, connections)",
            "src/library/ — Project reusable library (modules / cells / devices)",
            "src/*.placement.json — Spatial layout sources decoupled from logical topology",
            "build/ — Compiled OpenUSD scenes, SVG drawings, schedules, and DRC reports",
          ],
        },
      ],
    },
  },
  {
    id: "git",
    icon: "branch",
    zh: {
      category: "版本控制",
      name: "Git 与源代码管理",
      lead: "像开发软件一样管理工程设计变更：克隆、暂存、差异对比、提交图谱与审阅闭环。",
      blocks: [
        {
          sectionName: "克隆或初始化仓库",
          paragraphs: [
            "在未打开文件夹时，可以在资源管理器或源代码管理视图中直接点击「克隆仓库」，输入 HTTPS 或 SSH 地址并选择本地目录，Tex Studio 会自动执行 git clone 并打开项目。",
            "如果打开的本地文件夹尚未启用 Git，在源代码管理视图中点击「初始化 Git 仓库」即可原地初始化。",
          ],
          code: "git clone https://github.com/org/project.git\ngit status",
        },
        {
          sectionName: "日常变更与提交工作流",
          paragraphs: [
            "Tex Studio 不另建专有变更审批流，所有拓扑修改、布局拖动与参数调整都直接落盘为标准文本差异，由 Git 统一追踪与审查。",
          ],
          bullets: [
            "更改面板：按「暂存的更改 / 更改」分组展示所有修改文件，支持单文件或批量暂存、取消暂存与放弃更改。",
            "差异对比：单击任意修改文件在编辑器中打开并排或内联 Diff，清晰核对每一处工程参数变更。",
            "提交图谱：在底部的「图谱」面板查看分支拓扑与历史提交，点击任意提交可查看当次变更差异。",
            "管理范围：当子项目位于大仓库内时，可在「存储库」面板自由切换「当前项目」与「整个仓库」视角。",
          ],
          note: "在提交关键工程设计基线前，建议先运行 texsys check 与 texsys build 确认所有规则与守恒约束通过。",
        },
      ],
    },
    en: {
      category: "Version Control",
      name: "Git & Source Control",
      lead: "Manage engineering revisions like software: clone repositories, stage changes, inspect diffs, and browse commit graphs.",
      blocks: [
        {
          sectionName: "Clone or Initialize a Repository",
          paragraphs: [
            "With no folder open, click Clone Repository from Explorer or Source Control, enter an HTTPS or SSH Git URL, choose a destination directory, and Tex Studio clones and opens it automatically.",
            "If an open folder is not yet tracked by Git, click Initialize Git Repository directly inside Source Control.",
          ],
          code: "git clone https://github.com/org/project.git\ngit status",
        },
        {
          sectionName: "Staging, Diffs & Commit Graph",
          paragraphs: [
            "Every topology edit, layout placement, and parameter override writes directly to source files and appears as standard Git diffs.",
          ],
          bullets: [
            "Changes pane: groups Staged Changes and Working Changes with per-file or batch stage, unstage, and discard actions.",
            "Diff review: click any changed file to inspect exact line-by-line engineering diffs.",
            "Commit graph: expand the Graph pane to inspect branch lanes and open any historical commit diff.",
            "Repository scope: toggle between Current Project and Entire Repository when working inside a monorepo.",
          ],
          note: "Run texsys check and texsys build before committing a design baseline to verify all engineering constraints.",
        },
      ],
    },
  },
  {
    id: "architecture",
    icon: "layers",
    zh: {
      category: "系统工程建模",
      name: "Macro / Cell / Device 分层体系",
      lead: "采用领域无关的三层系统工程抽象，让数据中心、暖通、电力、机械等复杂系统共用同一套结构语言。",
      blocks: [
        {
          sectionName: "三层抽象定义",
          paragraphs: [
            "Tex Studio 将系统母版与工程实例统一划分为 Macro、Cell、Device 三个可折叠面板，避免把所有对象堆砌在同一层级，也避免绑定特定行业的硬编码分类。",
          ],
          bullets: [
            "Macro（宏模块 / 系统级封装）：顶层系统或包含多级复合子单元的大型子系统（如整机房系统、冷源站）。",
            "Cell（功能单元 / 标准单元）：可复用的局部组合体，封装若干原子器件与内部连接（如计算 Pod、泵组单元、支吊架组件）。",
            "Device（基础器件 / 原子设备）：不再向下分解的叶节点设备或元件，对外声明端口、包络尺寸与性能规格（如 CDU、机柜、阀门、交换机）。",
          ],
        },
        {
          sectionName: "自动推断与显式覆盖",
          paragraphs: [
            "工作台默认依据 SDL 组合深度与目录约定自动分层：系统入口及包含复合子对象的模块归为 Macro；封装叶器件的组合归为 Cell；无子实例的叶组件归为 Device。",
            "如需手动指定层级，可在 texsys.toml 的 studio.library_tags 或 studio.instance_tags 中声明 tier 字段，也可以声明任意自定义的领域维度标签。",
          ],
          code: '[studio.instance_tags."Hall.POD-1"]\ntier = "cell"\nzone = "North"',
        },
      ],
    },
    en: {
      category: "Systems Modeling",
      name: "Macro / Cell / Device Hierarchy",
      lead: "A domain-agnostic three-tier abstraction shared across datacenters, HVAC, power, mechanical, and cyber-physical systems.",
      blocks: [
        {
          sectionName: "Three-Tier Abstraction",
          paragraphs: [
            "Tex Studio organizes both reusable definitions and project instances into collapsible Macro, Cell, and Device panes without hardcoding industry-specific taxonomies.",
          ],
          bullets: [
            "Macro: top-level systems or multi-level composite subsystems containing internal cells and interconnects.",
            "Cell: reusable functional assemblies encapsulating leaf devices and local connections.",
            "Device: atomic leaf equipment or components declaring external ports, envelopes, and specifications.",
          ],
        },
        {
          sectionName: "Structural Inference & Custom Tags",
          paragraphs: [
            "Tiers are inferred automatically from SDL composition depth and library folders. You can explicitly override a tier or declare domain-specific tag dimensions in texsys.toml.",
          ],
          code: '[studio.instance_tags."Hall.POD-1"]\ntier = "cell"\nzone = "North"',
        },
      ],
    },
  },
  {
    id: "library",
    icon: "library",
    zh: {
      category: "系统工程建模",
      name: "母版库与工程能力包",
      lead: "管理项目内可复用母版、本机外部部件库与经版本锁定的工程能力包。",
      blocks: [
        {
          sectionName: "本地母版与依赖包",
          paragraphs: [
            "母版库展示当前项目 src/library/ 中的定义，以及在 texsys.toml 中声明并经 texsys.lock 锁定的部件包导出条目。默认按 Macro / Cell / Device 分层展示，也可切换「来源」卡片查看各包版本与锁定状态。",
          ],
          bullets: [
            "母版详情页：点击任意母版即可查看二维示意符号、三维包络尺寸、端口表、默认参数与本项目使用位置。",
            "本机外部库目录：即使尚未打开项目，也可预先登记本机包含 texsys.toml 的部件库目录，打开任意项目时随时浏览参考。",
            "依赖边界：浏览外部目录不会隐式改写项目依赖；正式引入需通过 CLI 执行 add / lock / sync。",
          ],
          code: "texsys add ../vendor-library\ntexsys lock\ntexsys sync",
        },
      ],
    },
    en: {
      category: "Systems Modeling",
      name: "Library & Engineering Packages",
      lead: "Browse project reusable masters, local external library folders, and version-locked component packages.",
      blocks: [
        {
          sectionName: "Local Masters & Locked Packages",
          paragraphs: [
            "The Library view surfaces definitions from src/library/ alongside exported components from locked dependencies in texsys.toml. Switch between Tiers (Macro / Cell / Device) and Sources cards anytime.",
          ],
          bullets: [
            "Master documents: inspect 2D symbols, 3D envelopes, ports, default parameters, and project usages.",
            "Local external libraries: register local component library directories even before opening a project.",
            "Explicit dependency lock: browsing never mutates dependencies; install and lock explicitly via CLI.",
          ],
          code: "texsys add ../vendor-library\ntexsys lock\ntexsys sync",
        },
      ],
    },
  },
  {
    id: "composition",
    icon: "system",
    zh: {
      category: "系统工程建模",
      name: "项目组成与布局源",
      lead: "通过卡片切换分层、结构树与母版类型视图，并结合手工优先的 .placement.json 布局源完成空间布置。",
      blocks: [
        {
          sectionName: "三张结构化视图卡片",
          paragraphs: [
            "项目组成侧栏内置三张领域无关的视图切换卡片，满足不同工程审阅任务：",
          ],
          bullets: [
            "分层（默认）：按 Macro / Cell / Device 三个可拖拽调高的面板展示实例，嵌套实例自动带紧凑父路径消歧。",
            "结构树：还原完整的系统包含层级（Root → 子系统 → 单元 → 器件）。",
            "类型：按所引用的母版定义自动聚合（如 CduUnit ×6、ComputePod ×4），便于快速盘点同类设备。",
          ],
        },
        {
          sectionName: "拓扑与空间布局解耦",
          paragraphs: [
            "逻辑连接写在 system.sdl.json，空间位姿写在独立的 *.placement.json 布局源文件中。在对应 Macro 的对象文档里可创建或打开布局源，直接将母版或已有实例拖入二维布局画布。",
          ],
          note: "程序化布局生成器写回的记录会标记 origin；手工拖动生成记录时自动转为已脱离（detached_from），确保下次重算不会覆盖人工微调。",
        },
      ],
    },
    en: {
      category: "Systems Modeling",
      name: "Project Composition & Layouts",
      lead: "Switch across Tiers, Tree, and Types cards and pair logical topology with manual-first .placement.json layout sources.",
      blocks: [
        {
          sectionName: "Three Structural View Cards",
          paragraphs: [
            "Project Composition provides three domain-agnostic view cards out of the box:",
          ],
          bullets: [
            "Tiers (default): resizable Macro, Cell, and Device panes with compact parent-path disambiguation.",
            "Tree: full nested system containment hierarchy.",
            "Types: automatic grouping by component definition for instant inventory review.",
          ],
        },
        {
          sectionName: "Decoupled Spatial Layouts",
          paragraphs: [
            "Logical netlists stay in system.sdl.json while spatial placements live in *.placement.json files. Create or open layout sources from a component's object document and drag items onto the layout canvas.",
          ],
          note: "Generated placements record their origin; dragging a generated item detaches it explicitly so future regeneration preserves manual edits.",
        },
      ],
    },
  },
  {
    id: "build",
    icon: "play",
    zh: {
      category: "构建与验证",
      name: "确定性构建与工程检查",
      lead: "从同一份权威设计源确定性编译三维场景、工程图纸、材料清册与 DRC 签核报告。",
      blocks: [
        {
          sectionName: "校验与构建流水线",
          paragraphs: [
            "Texsys 采用增量缓存与哈希溯源，构建产物与源输入通过 SHA-256 绑定。每次修改源文件后，可按需重跑校验与构建，并在工作台直接打开预览生成的产物文件。",
          ],
          code: "texsys check\ntexsys build",
          bullets: [
            "三维场景（*.usda）：在编辑器内直接交互浏览 OpenUSD 场景并叠加仿真/后处理场。",
            "工程图纸（*.svg）：缩放平移查看平面图、剖面图与立面图，重建时自动保持视口位置。",
            "清册与签核（*.csv / *.json）：直接作为普通文本或表格审阅，所有结论可追溯至精确源修订。",
          ],
        },
      ],
    },
    en: {
      category: "Build & Verification",
      name: "Deterministic Builds & Checks",
      lead: "Compile 3D OpenUSD scenes, SVG engineering drawings, BOM schedules, and DRC sign-off reports from one source of truth.",
      blocks: [
        {
          sectionName: "Check & Build Pipeline",
          paragraphs: [
            "Texsys tracks input digests with SHA-256 and caches valid build targets incrementally. Open generated deliverables directly as regular files in Tex Studio.",
          ],
          code: "texsys check\ntexsys build",
          bullets: [
            "3D Scenes (*.usda): inspect interactive OpenUSD models and CAE post-processing overlays.",
            "Drawings (*.svg): pan and zoom plans, sections, and elevations with preserved viewport state on rebuild.",
            "Schedules & Sign-off (*.csv / *.json): inspect tables and DRC reports traceable to exact source revisions.",
          ],
        },
      ],
    },
  },
  {
    id: "workbench",
    icon: "extensions",
    zh: {
      category: "入门指南",
      name: "工作台、面板与扩展",
      lead: "掌握统一侧栏面板容器、分栏编辑器组、内置终端与 Open VSX 扩展管理。",
      blocks: [
        {
          sectionName: "统一面板容器与快捷键",
          paragraphs: [
            "资源管理器、源代码管理、扩展、母版库与项目组成均采用统一的 VS Code 风格弹性面板容器：可点击标题平滑展开/收起，拖拽绿色分割线自由分配高度，双击分割线恢复默认比例。",
          ],
          bullets: [
            "扩展活动栏：即使尚未打开项目，也可直接搜索 Open VSX 市场、安装或管理本机 IDE 扩展。",
            "多编辑器分栏：支持左右/上下分栏同时对照源码、对象文档、二维图纸与三维场景。",
            "底部面板与终端：集成问题诊断、构建任务、输出通道与本机交互式终端。",
          ],
        },
      ],
    },
    en: {
      category: "Getting Started",
      name: "Workbench, Panes & Extensions",
      lead: "Master unified resizable side panes, split editor groups, integrated terminals, and Open VSX extensions.",
      blocks: [
        {
          sectionName: "Unified Side Panes & Extensions",
          paragraphs: [
            "Explorer, Source Control, Extensions, Library, and Project Composition share one resizable pane container: click headers to expand or collapse smoothly, drag dividers to resize, and double-click dividers to reset.",
          ],
          bullets: [
            "Extensions view: search Open VSX and manage installed IDE extensions even with no folder open.",
            "Editor groups: split panes side-by-side to compare source files, object documents, drawings, and 3D scenes.",
            "Bottom panel: access diagnostics, tasks, output channels, and native integrated terminals.",
          ],
        },
      ],
    },
  },
];
