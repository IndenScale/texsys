<script setup lang="ts">
withDefaults(
  defineProps<{
    eyebrow?: string;
    title: string;
    desc: string;
    ctaLabel?: string;
    ctaHref?: string;
    tone?: "brand" | "info" | "warning";
  }>(),
  {
    eyebrow: "",
    ctaLabel: "",
    ctaHref: "",
    tone: "brand",
  },
);
</script>

<template>
  <aside class="tx-callout" :class="`tone-${tone}`" aria-label="行动引导">
    <div class="tx-callout-body">
      <div v-if="eyebrow" class="tx-callout-eyebrow">{{ eyebrow }}</div>
      <div class="tx-callout-title">{{ title }}</div>
      <p class="tx-callout-desc">{{ desc }}</p>
      <div v-if="ctaLabel && ctaHref" class="tx-callout-actions">
        <a :href="ctaHref" class="tx-callout-btn">{{ ctaLabel }}</a>
      </div>
    </div>
  </aside>
</template>

<style scoped>
.tx-callout {
  margin: 18px 0 22px;
  padding: 16px 18px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  border-left: 3px solid var(--vp-c-brand-1);
  background: var(--tx-console-card-bg);
}

.tx-callout.tone-info {
  border-left-color: var(--tx-movement-accent);
}

.tx-callout.tone-warning {
  border-left-color: var(--vp-c-warning-1);
}

.tx-callout-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.tx-callout-eyebrow {
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.03em;
  color: var(--vp-c-brand-1);
}

.tx-callout.tone-info .tx-callout-eyebrow {
  color: var(--tx-movement-accent);
}

.tx-callout.tone-warning .tx-callout-eyebrow {
  color: var(--vp-c-warning-1);
}

.tx-callout-title {
  font-size: 15.5px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--vp-c-text-1);
}

.tx-callout-desc {
  margin: 0;
  font-size: 13.5px;
  font-weight: 400;
  line-height: 1.62;
  color: var(--vp-c-text-2);
}

.tx-callout-actions {
  margin-top: 6px;
}

.tx-callout-btn {
  display: inline-flex;
  align-items: center;
  height: 32px;
  padding: 0 14px;
  border-radius: var(--tx-radius-control);
  border: 1px solid var(--tx-brand-border);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  transition:
    background-color 120ms var(--tx-ease-standard),
    border-color 120ms var(--tx-ease-standard),
    color 120ms var(--tx-ease-standard);
}

.tx-callout-btn:hover {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-1);
  color: var(--tx-btn-primary-ink);
}
</style>
