<script setup lang="ts">
export interface CapabilityItem {
  tag?: string;
  title: string;
  desc: string;
  href: string;
}

withDefaults(
  defineProps<{
    items: CapabilityItem[];
    columns?: 2 | 3;
  }>(),
  {
    columns: 2,
  },
);
</script>

<template>
  <div class="tx-cap-grid" :class="`cols-${columns}`">
    <a v-for="item in items" :key="item.href + item.title" :href="item.href" class="tx-cap-card">
      <div v-if="item.tag" class="tx-cap-tag">{{ item.tag }}</div>
      <div class="tx-cap-title">{{ item.title }}</div>
      <p class="tx-cap-desc">{{ item.desc }}</p>
      <span class="tx-cap-arrow" aria-hidden="true">了解详情 →</span>
    </a>
  </div>
</template>

<style scoped>
.tx-cap-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 12px;
  margin: 16px 0 22px;
}

@media (min-width: 640px) {
  .tx-cap-grid.cols-2,
  .tx-cap-grid.cols-3 {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (min-width: 960px) {
  .tx-cap-grid.cols-3 {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

.tx-cap-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 15px 16px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--tx-console-card-bg);
  text-decoration: none;
  transition:
    border-color 140ms var(--tx-ease-standard),
    background-color 140ms var(--tx-ease-standard);
}

.tx-cap-card:hover {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-bg);
}

.tx-cap-tag {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--vp-c-brand-1);
}

.tx-cap-title {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.38;
  color: var(--vp-c-text-1);
}

.tx-cap-card:hover .tx-cap-title {
  color: var(--vp-c-brand-1);
}

.tx-cap-desc {
  margin: 0;
  font-size: 13px;
  font-weight: 400;
  line-height: 1.58;
  color: var(--vp-c-text-2);
  flex: 1 1 auto;
}

.tx-cap-arrow {
  margin-top: 4px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--vp-c-text-3);
  transition: color 120ms var(--tx-ease-standard);
}

.tx-cap-card:hover .tx-cap-arrow {
  color: var(--vp-c-brand-1);
}
</style>
