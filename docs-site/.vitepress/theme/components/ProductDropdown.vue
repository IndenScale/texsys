<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute } from "vitepress";

const open = ref(false);
const openedByHover = ref(false);
const rootEl = ref<HTMLElement | null>(null);
const route = useRoute();
let closeTimer: ReturnType<typeof setTimeout> | null = null;

interface ProductLink {
  title: string;
  desc: string;
  href: string;
  badge?: string;
}

const leftColumn: ProductLink[] = [
  {
    title: "Tex Studio 桌面端",
    desc: "免装 Python 的本地工程工作台（3D 预览 / 布局 / 机柜 / 智能体）",
    href: "/products/studio",
    badge: "Preview",
  },
  {
    title: "VS Code / Antigravity 扩展",
    desc: "在熟悉编辑器里获得实时报错定位、标准任务与 3D 预览",
    href: "/products/vscode",
    badge: "VSIX",
  },
  {
    title: "texsys CLI",
    desc: "终端与无界面工程检查、图纸编译、三维反算与方案综合",
    href: "/products/cli",
  },
];

const rightColumn: ProductLink[] = [
  {
    title: "MCP & AI 智能体",
    desc: "通过 11 项安全工具接入主流 AI 助手，改图先预览再留痕",
    href: "/docs/ai-agents/mcp",
  },
  {
    title: "CI/CD & DevOps",
    desc: "接入 Git 自动审查门禁，生成可追溯审查报告与对比摘要",
    href: "/docs/workflows/ci-devops",
  },
  {
    title: "能力包与 PDK（TPM）",
    desc: "12 族厂商公开 PDK、GB 50174 规则包与版本锁定管理",
    href: "/docs/packages/overview",
  },
];

function cancelClose() {
  if (closeTimer) {
    clearTimeout(closeTimer);
    closeTimer = null;
  }
}

function scheduleClose() {
  cancelClose();
  closeTimer = setTimeout(() => {
    open.value = false;
    openedByHover.value = false;
  }, 140);
}

function onMouseEnter() {
  cancelClose();
  if (!open.value) {
    open.value = true;
    openedByHover.value = true;
  }
}

function onMouseLeave() {
  scheduleClose();
}

function onTriggerClick() {
  cancelClose();
  // First click after pointer-enter locks the hover-opened panel open instead of closing it
  if (open.value && openedByHover.value) {
    openedByHover.value = false;
    return;
  }
  open.value = !open.value;
  openedByHover.value = false;
}

function close() {
  cancelClose();
  open.value = false;
  openedByHover.value = false;
}

function onDocumentClick(event: MouseEvent) {
  if (rootEl.value && !rootEl.value.contains(event.target as Node)) {
    close();
  }
}

function onKeyDown(event: KeyboardEvent) {
  if (event.key === "Escape") {
    close();
  }
}

onMounted(() => {
  document.addEventListener("click", onDocumentClick);
  document.addEventListener("keydown", onKeyDown);
});

onBeforeUnmount(() => {
  cancelClose();
  document.removeEventListener("click", onDocumentClick);
  document.removeEventListener("keydown", onKeyDown);
});
</script>

<template>
  <div
    ref="rootEl"
    class="tx-nav-product-anchor"
    @mouseenter="onMouseEnter"
    @mouseleave="onMouseLeave"
  >
    <button
      type="button"
      class="tx-product-trigger"
      :class="{ active: open || route.path.startsWith('/products/') }"
      :aria-expanded="open"
      aria-haspopup="true"
      @click="onTriggerClick"
    >
      <span>产品</span>
      <svg class="tx-chevron" viewBox="0 0 16 16" aria-hidden="true">
        <path
          d="M4 6l4 4 4-4"
          fill="none"
          stroke="currentColor"
          stroke-width="1.4"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
    </button>

    <div v-show="open" class="tx-product-panel" role="menu" aria-label="TexSys 产品矩阵">
      <div class="tx-product-col">
        <div class="tx-col-heading">立即使用 TexSys</div>
        <a
          v-for="item in leftColumn"
          :key="item.href"
          :href="item.href"
          class="tx-product-item"
          role="menuitem"
          @click="close"
        >
          <div class="tx-item-title-row">
            <span class="tx-item-title">{{ item.title }}</span>
            <span v-if="item.badge" class="tx-item-badge">{{ item.badge }}</span>
          </div>
          <p class="tx-item-desc">{{ item.desc }}</p>
        </a>
      </div>

      <div class="tx-product-divider" aria-hidden="true"></div>

      <div class="tx-product-col">
        <div class="tx-col-heading">集成与能力生态</div>
        <a
          v-for="item in rightColumn"
          :key="item.href"
          :href="item.href"
          class="tx-product-item"
          role="menuitem"
          @click="close"
        >
          <div class="tx-item-title-row">
            <span class="tx-item-title">{{ item.title }}</span>
          </div>
          <p class="tx-item-desc">{{ item.desc }}</p>
        </a>
      </div>
    </div>
  </div>
</template>

<style scoped>
.tx-nav-product-anchor {
  position: relative;
  display: none;
  align-items: center;
}

@media (min-width: 768px) {
  .tx-nav-product-anchor {
    display: inline-flex;
  }
}

.tx-product-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: var(--vp-nav-height);
  padding: 0 10px;
  border: 0;
  background: transparent;
  color: var(--vp-c-text-1);
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: color 140ms var(--tx-ease-standard);
}

.tx-product-trigger:hover,
.tx-product-trigger.active {
  color: var(--vp-c-brand-1);
}

.tx-chevron {
  width: 14px;
  height: 14px;
  opacity: 0.72;
  transition: transform 140ms var(--tx-ease-standard);
}

.tx-product-trigger[aria-expanded="true"] .tx-chevron {
  transform: rotate(180deg);
}

.tx-product-panel {
  position: absolute;
  top: calc(100% - 4px);
  left: -12px;
  width: 616px;
  white-space: normal;
  display: grid;
  grid-template-columns: 1fr 1px 1fr;
  gap: 12px;
  padding: 16px 18px;
  background: var(--vp-c-bg-elv);
  border: 1px solid var(--vp-c-border);
  border-radius: var(--tx-radius-card);
  box-shadow: var(--tx-panel-shadow);
  z-index: 60;
}

.tx-product-divider {
  background: var(--vp-c-divider);
  margin: 4px 0;
}

.tx-product-col {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.tx-col-heading {
  padding: 4px 10px 8px;
  font-size: 12px;
  font-weight: 500;
  color: var(--vp-c-text-3);
}

.tx-product-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 9px 10px;
  border-radius: var(--tx-radius-control);
  text-decoration: none;
  transition: background-color 120ms var(--tx-ease-standard);
}

.tx-product-item:hover {
  background: var(--vp-c-bg-soft);
}

.tx-item-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.tx-item-title {
  font-size: 14px;
  font-weight: 500;
  color: var(--vp-c-text-1);
}

.tx-product-item:hover .tx-item-title {
  color: var(--vp-c-brand-1);
}

.tx-item-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: var(--tx-radius-control);
  border: 1px solid var(--tx-brand-badge-border);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-size: 11px;
  font-weight: 500;
  line-height: 1.4;
}

.tx-item-desc {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--vp-c-text-2);
}
</style>
