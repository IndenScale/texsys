import { defineConfig, type DefaultTheme } from "vitepress";

const gettingStartedSidebar: DefaultTheme.SidebarItem[] = [
  {
    text: "从这里开始",
    items: [
      { text: "快速入门", link: "/docs/" },
      { text: "核心概念与术语速译", link: "/docs/get-started/concepts" },
      { text: "10 分钟交互式实操教程", link: "/docs/get-started/tutorial" },
      { text: "项目目录与配置文件", link: "/docs/get-started/project-layout" },
      { text: "安装、离线部署与容器", link: "/docs/setup/installation" },
    ],
  },
  {
    text: "IDE 扩展程序",
    items: [
      { text: "IDE 扩展概览", link: "/docs/setup/ide-integration" },
      { text: "Visual Studio Code", link: "/docs/setup/vscode" },
      { text: "Antigravity IDE", link: "/docs/setup/antigravity" },
      { text: "其他编辑器与 LSP / ACP", link: "/docs/setup/other-editors" },
    ],
  },
  {
    text: "命令行与迁移",
    items: [
      { text: "CLI 设置与实用技巧", link: "/docs/get-started/cli-tips" },
      { text: "从传统 CAD 与 Excel 迁移", link: "/docs/get-started/migration" },
    ],
  },
  {
    text: "帮助与资源",
    items: [
      { text: "故障排查手册", link: "/docs/setup/troubleshooting" },
      { text: "常见问题解答（FAQ）", link: "/docs/get-started/faq" },
    ],
  },
];

const studioSidebar: DefaultTheme.SidebarItem[] = [
  {
    text: "Tex Studio 界面与编辑",
    items: [
      { text: "工作台概览与核心原则", link: "/docs/studio/workbench" },
      { text: "用户界面与多栏布局", link: "/docs/studio/user-interface" },
      { text: "编辑 SDL 与智能辅助", link: "/docs/studio/editing-and-lsp" },
      { text: "母版库与项目设计索引", link: "/docs/studio/design-index" },
      { text: "三维 OpenUSD 场景与图纸预览", link: "/docs/studio/3d-and-previews" },
    ],
  },
  {
    text: "图形编辑与专业插件",
    items: [
      { text: "可视化布局与机柜规划", link: "/docs/studio/layout-and-rack-planner" },
      { text: "专业工作台插件（HVAC / 机柜）", link: "/docs/studio/plugins" },
    ],
  },
  {
    text: "版本控制、终端与运行验证",
    items: [
      { text: "源代码管理（Git）与语义 Diff", link: "/docs/studio/source-control" },
      { text: "集成终端与工作区设置", link: "/docs/studio/terminal-and-settings" },
      { text: "运行验证、任务与仿真调试", link: "/docs/studio/run-and-verify" },
    ],
  },
];

const workflowsSidebar: DefaultTheme.SidebarItem[] = [
  {
    text: "建模、检查与同源交付",
    items: [
      { text: "声明式建模与 SDL 语法", link: "/docs/workflows/modeling-and-diagnostics" },
      { text: "三级双锚定诊断、Lint 与格式化", link: "/docs/workflows/diagnostics-and-lint" },
      { text: "同源出图与多专业交付构建", link: "/docs/workflows/build-and-deliverables" },
      { text: "无界面 CI/CD、SARIF 与质量门禁", link: "/docs/workflows/ci-devops" },
    ],
  },
  {
    text: "物理反算、仿真与综合",
    items: [
      { text: "LVS 对账与三维 PEX 寄生提取", link: "/docs/workflows/pex-and-simulation" },
      { text: "动态仿真与 FMU / OpenModelica 联仿", link: "/docs/workflows/dynamic-simulation" },
      { text: "几何事件与三维碰撞检查", link: "/docs/workflows/geometry-collision" },
      { text: "快/慢双循环工程综合", link: "/docs/workflows/dual-loop-synthesis" },
      { text: "结果解读、证据溯源与人工签核", link: "/docs/workflows/evidence-and-signoff" },
    ],
  },
  {
    text: "行业实战案例",
    items: [
      { text: "AIDC 智算中心实战", link: "/docs/domains/aidc" },
      { text: "暖通冷站与同源出图实战", link: "/docs/domains/hvac" },
    ],
  },
];

const ecosystemSidebar: DefaultTheme.SidebarItem[] = [
  {
    text: "AI 与智能体协作",
    items: [
      { text: "AI 协作概览与工程红线", link: "/docs/ai-agents/overview" },
      { text: "Tex Studio 内置智能体与权限配置", link: "/docs/ai-agents/studio-agent" },
      { text: "MCP Server 接入与 11 项工具", link: "/docs/ai-agents/mcp" },
      { text: "计划式安全改图指南", link: "/docs/ai-agents/plan-and-apply" },
      { text: "跨宿主互操作协议总览", link: "/docs/ai-agents/protocols" },
    ],
  },
  {
    text: "能力包与 PDK 生态",
    items: [
      { text: "能力包、TPM 与多视图 PDK 概览", link: "/docs/packages/overview" },
      { text: "依赖管理与版本锁定", link: "/docs/packages/dependencies" },
      { text: "编写、测试与发布自定义能力包", link: "/docs/packages/authoring" },
      { text: "搭建本地与静态 TPM 包源", link: "/docs/packages/registry" },
      { text: "GB 50174-2017 规范规则包", link: "/docs/packages/gb50174" },
      { text: "官方能力包与 PDK 目录", link: "/docs/packages/catalog" },
    ],
  },
];

const referenceSidebar: DefaultTheme.SidebarItem[] = [
  {
    text: "命令与数据契约",
    items: [
      { text: "CLI 命令参考手册", link: "/docs/reference/cli" },
      { text: "JSON Schema 数据契约", link: "/docs/reference/schemas" },
      { text: "texsys.toml 与工作区配置参考", link: "/docs/reference/manifest" },
    ],
  },
  {
    text: "状态、规则码与快捷键",
    items: [
      { text: "退出码、参数状态与证据速查", link: "/docs/reference/exit-codes" },
      { text: "诊断规则码与排障参考", link: "/docs/reference/diagnostic-codes" },
      { text: "Tex Studio 键盘快捷键速查", link: "/docs/reference/keybindings" },
    ],
  },
];

export default defineConfig({
  lang: "zh-CN",
  title: "TexSys",
  description:
    "System Design Automation（系统设计自动化）声明式工程开发环境、Tex Studio、VS Code 扩展与技术文档",
  appearance: { initialValue: "light" as never },
  cleanUrls: true,
  lastUpdated: true,
  srcExclude: ["README.md", "scripts/**"],
  ignoreDeadLinks: [/^\/downloads\//, /^\/registry\//],

  head: [
    ["link", { rel: "icon", type: "image/svg+xml", href: "/favicon.svg" }],
    ["meta", { name: "theme-color", content: "#087f72" }],
  ],

  themeConfig: {
    logo: {
      light: "/brand/texsys-mark-light.svg",
      dark: "/brand/texsys-mark-dark.svg",
      alt: "TexSys",
    },
    siteTitle: "TexSys",

    nav: [
      { text: "文档", link: "/docs/", activeMatch: "^/docs/" },
      { text: "案例", link: "/docs/domains/aidc" },
      { text: "更新日志", link: "/releases" },
      {
        text: "Movement.",
        link: "https://movement-engineering-20261111.hfu7565ytru.chatgpt.site/",
      },
    ],

    sidebar: {
      "/docs/studio/": studioSidebar,
      "/docs/workflows/": workflowsSidebar,
      "/docs/domains/": workflowsSidebar,
      "/docs/ai-agents/": ecosystemSidebar,
      "/docs/packages/": ecosystemSidebar,
      "/docs/reference/": referenceSidebar,
      "/docs/": gettingStartedSidebar,
      "/products/": [
        {
          text: "产品入口",
          items: [
            { text: "Tex Studio 桌面端", link: "/products/studio" },
            { text: "VS Code / Antigravity 扩展", link: "/products/vscode" },
            { text: "texsys CLI 与无界面内核", link: "/products/cli" },
            { text: "下载中心", link: "/download" },
          ],
        },
      ],
    },

    socialLinks: [{ icon: "github", link: "https://github.com/IndenScale/texsys" }],

    editLink: {
      pattern: "https://github.com/IndenScale/texsys/edit/main/docs-site/:path",
      text: "在 GitHub 上改进此页",
    },

    outline: {
      level: [2, 3],
      label: "本页目录",
    },

    docFooter: {
      prev: "上一篇",
      next: "下一篇",
    },

    lastUpdated: {
      text: "最后更新",
    },

    sidebarMenuLabel: "目录",
    returnToTopLabel: "返回顶部",
    darkModeSwitchLabel: "外观模式",

    search: {
      provider: "local",
      options: {
        translations: {
          button: {
            buttonText: "搜索文档",
            buttonAriaLabel: "搜索文档",
          },
          modal: {
            displayDetails: "显示详细列表",
            resetButtonTitle: "清除查询",
            backButtonTitle: "关闭搜索",
            noResultsText: "未找到相关结果",
            footer: {
              selectText: "选择",
              navigateText: "切换",
              closeText: "关闭",
            },
          },
        },
      },
    },
  },
});
