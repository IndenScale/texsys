<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vitepress";

const route = useRoute();

interface PillarTab {
  id: string;
  label: string;
  href: string;
}

const pillars: PillarTab[] = [
  { id: "quickstart", label: "快速入门", href: "/docs/" },
  { id: "studio", label: "工作台与编辑器", href: "/docs/studio/workbench" },
  { id: "workflows", label: "工程工作流", href: "/docs/workflows/modeling-and-diagnostics" },
  { id: "ecosystem", label: "AI 与能力包", href: "/docs/ai-agents/overview" },
  { id: "reference", label: "命令与参考", href: "/docs/reference/cli" },
];

const activeId = computed(() => {
  const path = route.path || "";
  if (path.startsWith("/docs/studio/")) {
    return "studio";
  }
  if (path.startsWith("/docs/workflows/") || path.startsWith("/docs/domains/")) {
    return "workflows";
  }
  if (path.startsWith("/docs/ai-agents/") || path.startsWith("/docs/packages/")) {
    return "ecosystem";
  }
  if (path.startsWith("/docs/reference/")) {
    return "reference";
  }
  return "quickstart";
});
</script>

<template>
  <div class="tx-subheader">
    <nav class="tx-subheader-nav" aria-label="文档产品域切换">
      <a
        v-for="item in pillars"
        :key="item.id"
        :href="item.href"
        class="tx-subheader-tab"
        :class="{ active: activeId === item.id }"
      >
        {{ item.label }}
      </a>
    </nav>
  </div>
</template>

<style scoped>
.tx-subheader {
  position: relative;
  order: -1;
  width: 100%;
  height: 46px;
  padding: 0 20px;
  display: flex;
  align-items: center;
  background: var(--tx-subnav-bg);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--vp-c-divider);
  z-index: 28;
}

@media (min-width: 960px) {
  .tx-subheader {
    position: fixed;
    top: var(--vp-nav-height);
    left: 0;
    right: 0;
    order: initial;
  }
}

.tx-subheader-nav {
  display: flex;
  align-items: center;
  gap: 6px;
  overflow-x: auto;
  scrollbar-width: none;
}

.tx-subheader-nav::-webkit-scrollbar {
  display: none;
}

.tx-subheader-tab {
  display: inline-flex;
  align-items: center;
  height: 30px;
  padding: 0 13px;
  border-radius: 999px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--vp-c-text-2);
  font-size: 13.5px;
  font-weight: 500;
  white-space: nowrap;
  text-decoration: none;
  transition:
    color 120ms var(--tx-ease-standard),
    background-color 120ms var(--tx-ease-standard),
    border-color 120ms var(--tx-ease-standard);
}

.tx-subheader-tab:hover {
  color: var(--vp-c-text-1);
}

.tx-subheader-tab.active {
  color: var(--vp-c-text-1);
  background: var(--tx-subnav-pill-bg);
  border-color: var(--tx-subnav-pill-border);
}
</style>
