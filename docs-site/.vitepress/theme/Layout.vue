<script setup lang="ts">
import { computed } from "vue";
import DefaultTheme from "vitepress/theme";
import { useData, useRoute } from "vitepress";
import ProductDropdown from "./components/ProductDropdown.vue";
import DocPageTools from "./components/DocPageTools.vue";
import DocsSubNav from "./components/DocsSubNav.vue";
import SearchGuidance from "./components/SearchGuidance.vue";
import AsideRelated from "./components/AsideRelated.vue";

const { Layout } = DefaultTheme;
const { frontmatter, isDark } = useData();
const route = useRoute();

const isDocsRoute = computed(() => (route.path || "").startsWith("/docs"));
const showDocTools = computed(
  () => isDocsRoute.value || (route.path || "").startsWith("/products/"),
);
</script>

<template>
  <div :class="{ 'tx-has-docs-subnav': isDocsRoute }">
    <Layout>
      <template #layout-top>
        <DocsSubNav v-if="isDocsRoute" />
      </template>

      <template #nav-bar-content-before>
        <ProductDropdown />
      </template>

      <template #nav-bar-content-after>
        <div class="tx-nav-cta-wrap">
          <a href="/download" class="tx-nav-cta">
            <svg class="tx-cta-icon" viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M8 2.5v7.5m0 0L4.8 6.8M8 10l3.2-3.2M3 12.5v1h10v-1"
                fill="none"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
            <span>立即下载</span>
          </a>
        </div>
      </template>

      <template #nav-screen-content-before>
        <div class="tx-mobile-products">
          <div class="tx-mobile-heading">产品入口</div>
          <a href="/products/studio" class="tx-mobile-link">Tex Studio 桌面端</a>
          <a href="/products/vscode" class="tx-mobile-link">VS Code / Antigravity 扩展</a>
          <a href="/products/cli" class="tx-mobile-link">texsys CLI</a>
          <a href="/docs/ai-agents/mcp" class="tx-mobile-link">MCP &amp; AI 智能体</a>
          <a href="/download" class="tx-mobile-cta">立即下载</a>
        </div>
      </template>

      <template #doc-before>
        <DocPageTools v-if="showDocTools" />
      </template>

      <template #aside-bottom>
        <AsideRelated />
      </template>

      <template #layout-bottom>
        <SearchGuidance />
        <footer v-if="frontmatter.layout === 'page'" class="tx-site-footer">
          <div class="tx-site-footer-inner">
            <div class="tx-site-footer-brand">
              <img
                :src="isDark ? '/brand/texsys-mark-dark.svg' : '/brand/texsys-mark-light.svg'"
                alt="TexSys"
                width="20"
                height="20"
              />
              <span>TexSys · System Design Automation</span>
            </div>
            <nav class="tx-site-footer-links" aria-label="页脚链接">
              <a href="/docs/">技术文档</a>
              <a href="/download">下载中心</a>
              <a href="/releases">更新日志</a>
              <a href="/docs/reference/cli">CLI 参考</a>
              <a href="/llms.txt" target="_blank" rel="noopener">llms.txt</a>
              <a
                href="https://movement-engineering-20261111.hfu7565ytru.chatgpt.site/"
                target="_blank"
                rel="noopener"
              >
                Movement. 思想站 ↗
              </a>
            </nav>
            <span>确定性编译 · 证据可追溯 · 自动化不转移责任</span>
          </div>
        </footer>
      </template>
    </Layout>
  </div>
</template>

<style scoped>
.tx-nav-cta-wrap {
  display: none;
}

@media (min-width: 768px) {
  .tx-nav-cta-wrap {
    display: inline-flex;
    align-items: center;
  }
}

.tx-mobile-products {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 0 14px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--vp-c-divider);
}

.tx-mobile-heading {
  font-size: 12px;
  font-weight: 500;
  color: var(--vp-c-text-3);
  margin-bottom: 4px;
}

.tx-mobile-link {
  font-size: 14px;
  font-weight: 500;
  color: var(--vp-c-text-1);
  padding: 6px 0;
  text-decoration: none;
}

.tx-mobile-cta {
  display: inline-flex;
  justify-content: center;
  align-items: center;
  height: 36px;
  margin-top: 8px;
  border-radius: var(--tx-radius-control);
  background: var(--vp-c-brand-1);
  color: var(--tx-btn-primary-ink);
  font-size: 13.5px;
  font-weight: 500;
  text-decoration: none;
}
</style>
