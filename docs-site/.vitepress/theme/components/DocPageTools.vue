<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useData } from "vitepress";

const { page, frontmatter } = useData();
const menuOpen = ref(false);
const copyState = ref<"idle" | "copied" | "error">("idle");
const dropdownEl = ref<HTMLElement | null>(null);

const markdownHref = computed(() => {
  const rel = page.value.relativePath || "index.md";
  return "/" + rel.replace(/^\/+/, "");
});

const crumbs = computed(() => {
  const rel = page.value.relativePath || "";
  if (rel === "docs/get-started/cli-tips.md" || rel === "docs/get-started/migration.md") {
    return { pillar: "快速入门", group: "命令行与迁移" };
  }
  if (
    rel === "docs/setup/ide-integration.md" ||
    rel === "docs/setup/vscode.md" ||
    rel === "docs/setup/antigravity.md" ||
    rel === "docs/setup/other-editors.md"
  ) {
    return { pillar: "快速入门", group: "IDE 扩展程序" };
  }
  if (rel === "docs/setup/troubleshooting.md" || rel === "docs/get-started/faq.md") {
    return { pillar: "快速入门", group: "帮助与资源" };
  }
  if (
    rel.startsWith("docs/get-started/") ||
    rel === "docs/setup/installation.md" ||
    rel === "docs/index.md"
  ) {
    return { pillar: "快速入门", group: "从这里开始" };
  }
  if (rel === "docs/studio/layout-and-rack-planner.md" || rel === "docs/studio/plugins.md") {
    return { pillar: "工作台与编辑器", group: "图形编辑与专业插件" };
  }
  if (
    rel === "docs/studio/source-control.md" ||
    rel === "docs/studio/terminal-and-settings.md" ||
    rel === "docs/studio/run-and-verify.md"
  ) {
    return { pillar: "工作台与编辑器", group: "版本控制、终端与运行验证" };
  }
  if (rel.startsWith("docs/studio/")) {
    return { pillar: "工作台与编辑器", group: "Tex Studio 界面与编辑" };
  }
  if (
    rel === "docs/workflows/pex-and-simulation.md" ||
    rel === "docs/workflows/dynamic-simulation.md" ||
    rel === "docs/workflows/geometry-collision.md" ||
    rel === "docs/workflows/dual-loop-synthesis.md" ||
    rel === "docs/workflows/evidence-and-signoff.md"
  ) {
    return { pillar: "工程工作流", group: "物理反算、仿真与综合" };
  }
  if (rel.startsWith("docs/workflows/")) {
    return { pillar: "工程工作流", group: "建模、检查与同源交付" };
  }
  if (rel.startsWith("docs/domains/")) {
    return { pillar: "工程工作流", group: "行业实战案例" };
  }
  if (rel.startsWith("docs/ai-agents/")) {
    return { pillar: "AI 与能力包", group: "AI 与智能体协作" };
  }
  if (rel.startsWith("docs/packages/")) {
    return { pillar: "AI 与能力包", group: "能力包与 PDK 生态" };
  }
  if (
    rel === "docs/reference/exit-codes.md" ||
    rel === "docs/reference/diagnostic-codes.md" ||
    rel === "docs/reference/keybindings.md"
  ) {
    return { pillar: "命令与参考", group: "状态、规则码与快捷键" };
  }
  if (rel.startsWith("docs/reference/")) {
    return { pillar: "命令与参考", group: "命令与数据契约" };
  }
  if (rel.startsWith("products/")) {
    return { pillar: "产品", group: "产品入口" };
  }
  return { pillar: "快速入门", group: "从这里开始" };
});

const pageTitle = computed(() => {
  const t = frontmatter.value?.title || page.value?.title || "";
  return typeof t === "string" ? t : "";
});

watch(
  () => page.value.relativePath,
  () => {
    copyState.value = "idle";
    menuOpen.value = false;
  },
);

async function copyMarkdown() {
  try {
    const res = await fetch(markdownHref.value);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const text = await res.text();
    await navigator.clipboard.writeText(text);
    copyState.value = "copied";
    setTimeout(() => {
      if (copyState.value === "copied") copyState.value = "idle";
    }, 2000);
  } catch {
    copyState.value = "error";
  }
}

function onDocClick(event: MouseEvent) {
  if (menuOpen.value && dropdownEl.value && !dropdownEl.value.contains(event.target as Node)) {
    menuOpen.value = false;
  }
}

function onKeyDown(event: KeyboardEvent) {
  if (event.key === "Escape") {
    menuOpen.value = false;
  }
}

onMounted(() => {
  document.addEventListener("click", onDocClick);
  document.addEventListener("keydown", onKeyDown);
});

onBeforeUnmount(() => {
  document.removeEventListener("click", onDocClick);
  document.removeEventListener("keydown", onKeyDown);
});
</script>

<template>
  <div class="tx-doc-tools">
    <nav class="tx-doc-breadcrumb" aria-label="页面路径">
      <span>{{ crumbs.pillar }}</span>
      <span class="tx-crumb-sep" aria-hidden="true">›</span>
      <span>{{ crumbs.group }}</span>
      <template v-if="pageTitle">
        <span class="tx-crumb-sep" aria-hidden="true">›</span>
        <span class="tx-doc-current">{{ pageTitle }}</span>
      </template>
    </nav>

    <div ref="dropdownEl" class="tx-md-dropdown">
      <button
        type="button"
        class="tx-md-trigger"
        :aria-expanded="menuOpen"
        aria-haspopup="menu"
        @click="menuOpen = !menuOpen"
      >
        <span>{{ copyState === "copied" ? "已复制 Markdown" : "Markdown" }}</span>
        <svg class="tx-md-caret" viewBox="0 0 16 16" aria-hidden="true">
          <path
            d="M4.5 6.5 8 10l3.5-3.5"
            fill="none"
            stroke="currentColor"
            stroke-width="1.4"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
      </button>

      <div v-if="menuOpen" class="tx-md-menu" role="menu" aria-label="Markdown 操作">
        <button type="button" class="tx-md-item" role="menuitem" @click="copyMarkdown">
          <span v-if="copyState === 'copied'">已复制本页 Markdown ✓</span>
          <span v-else-if="copyState === 'error'">复制失败，请点击查看 .md</span>
          <span v-else>复制 Markdown</span>
        </button>
        <a
          class="tx-md-item"
          role="menuitem"
          :href="markdownHref"
          target="_blank"
          rel="noopener"
          @click="menuOpen = false"
        >
          <span>查看 .md 原文</span>
          <span class="tx-md-ext" aria-hidden="true">↗</span>
        </a>
        <a
          class="tx-md-item"
          role="menuitem"
          href="/llms.txt"
          target="_blank"
          rel="noopener"
          @click="menuOpen = false"
        >
          <span>查看全站 llms.txt</span>
          <span class="tx-md-ext" aria-hidden="true">↗</span>
        </a>
      </div>
    </div>
  </div>
</template>

<style scoped>
.tx-doc-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 14px;
}

.tx-doc-breadcrumb {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 400;
  color: var(--vp-c-text-3);
}

.tx-crumb-sep {
  opacity: 0.7;
}

.tx-doc-current {
  color: var(--vp-c-text-2);
  font-weight: 500;
}

.tx-md-dropdown {
  position: relative;
}

.tx-md-trigger {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
  color: var(--vp-c-text-1);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition:
    border-color 120ms var(--tx-ease-standard),
    background-color 120ms var(--tx-ease-standard);
}

.tx-md-trigger:hover {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-bg);
}

.tx-md-caret {
  width: 13px;
  height: 13px;
  opacity: 0.75;
}

.tx-md-menu {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  min-width: 176px;
  padding: 6px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-elv);
  box-shadow: var(--tx-panel-shadow);
  display: flex;
  flex-direction: column;
  gap: 2px;
  z-index: 40;
}

.tx-md-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: var(--tx-radius-control);
  background: transparent;
  color: var(--vp-c-text-2);
  font-size: 12.5px;
  font-weight: 500;
  text-align: left;
  text-decoration: none;
  cursor: pointer;
  transition:
    background-color 120ms var(--tx-ease-standard),
    color 120ms var(--tx-ease-standard);
}

.tx-md-item:hover {
  background: var(--vp-c-bg-alt);
  color: var(--vp-c-text-1);
}

.tx-md-ext {
  font-size: 11px;
  color: var(--vp-c-text-3);
}
</style>
