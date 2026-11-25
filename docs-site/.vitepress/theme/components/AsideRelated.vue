<script setup lang="ts">
import { computed } from "vue";
import { useData } from "vitepress";

interface RelatedCard {
  title: string;
  desc: string;
  cta: string;
  href: string;
}

const { frontmatter } = useData();

const items = computed<RelatedCard[]>(() => {
  const raw = frontmatter.value?.related;
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (x): x is RelatedCard =>
      Boolean(x) &&
      typeof x.title === "string" &&
      typeof x.desc === "string" &&
      typeof x.cta === "string" &&
      typeof x.href === "string",
  );
});
</script>

<template>
  <section v-if="items.length" class="tx-aside-related" aria-label="相关引导">
    <div class="tx-related-heading">相关引导</div>
    <div class="tx-related-list">
      <div v-for="item in items" :key="item.href + item.title" class="tx-related-card">
        <div class="tx-related-title">{{ item.title }}</div>
        <p class="tx-related-desc">{{ item.desc }}</p>
        <a :href="item.href" class="tx-related-cta">{{ item.cta }}</a>
      </div>
    </div>
  </section>
</template>

<style scoped>
.tx-aside-related {
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid var(--vp-c-divider);
}

.tx-related-heading {
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--vp-c-text-3);
  margin-bottom: 10px;
}

.tx-related-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tx-related-card {
  padding: 12px 13px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--tx-console-card-bg);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.tx-related-title {
  font-size: 13px;
  font-weight: 600;
  line-height: 1.38;
  color: var(--vp-c-text-1);
}

.tx-related-desc {
  margin: 0;
  font-size: 12px;
  font-weight: 400;
  line-height: 1.52;
  color: var(--vp-c-text-2);
}

.tx-related-cta {
  display: inline-flex;
  align-items: center;
  align-self: flex-start;
  height: 28px;
  margin-top: 2px;
  padding: 0 10px;
  border-radius: var(--tx-radius-control);
  border: 1px solid var(--tx-brand-border);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
  transition:
    background-color 120ms var(--tx-ease-standard),
    border-color 120ms var(--tx-ease-standard),
    color 120ms var(--tx-ease-standard);
}

.tx-related-cta:hover {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-1);
  color: var(--tx-btn-primary-ink);
}
</style>
