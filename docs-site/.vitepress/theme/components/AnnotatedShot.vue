<script setup lang="ts">
import { ref } from "vue";

export interface ShotPin {
  num: number;
  x: number;
  y: number;
  title: string;
  desc: string;
}

defineProps<{
  src: string;
  alt: string;
  title?: string;
  caption?: string;
  pins: ShotPin[];
}>();

const activeNum = ref<number | null>(null);

function togglePin(num: number) {
  activeNum.value = activeNum.value === num ? null : num;
}
</script>

<template>
  <figure class="tx-shot-wrap">
    <div class="tx-shot-frame">
      <div v-if="title" class="tx-shot-bar">
        <div class="tx-shot-dots" aria-hidden="true">
          <span></span>
          <span></span>
          <span></span>
        </div>
        <span class="tx-shot-title tx-mono-num">{{ title }}</span>
      </div>

      <div class="tx-shot-stage">
        <img :src="src" :alt="alt" loading="lazy" class="tx-shot-img" />

        <button
          v-for="pin in pins"
          :key="pin.num"
          type="button"
          class="tx-shot-pin"
          :class="{ active: activeNum === pin.num }"
          :style="{ left: `${pin.x}%`, top: `${pin.y}%` }"
          :aria-label="`标注 ${pin.num}：${pin.title}`"
          :aria-pressed="activeNum === pin.num"
          @mouseenter="activeNum = pin.num"
          @mouseleave="activeNum = null"
          @focus="activeNum = pin.num"
          @blur="activeNum = null"
          @click="togglePin(pin.num)"
        >
          {{ pin.num }}
        </button>
      </div>
    </div>

    <div v-if="pins.length" class="tx-shot-legend">
      <button
        v-for="pin in pins"
        :key="`legend-${pin.num}`"
        type="button"
        class="tx-legend-item"
        :class="{ active: activeNum === pin.num }"
        @mouseenter="activeNum = pin.num"
        @mouseleave="activeNum = null"
        @focus="activeNum = pin.num"
        @blur="activeNum = null"
        @click="togglePin(pin.num)"
      >
        <span class="tx-legend-num tx-mono-num">{{ pin.num }}</span>
        <span class="tx-legend-text">
          <span class="tx-legend-title">{{ pin.title }}</span>
          <span class="tx-legend-desc">{{ pin.desc }}</span>
        </span>
      </button>
    </div>

    <figcaption v-if="caption" class="tx-shot-caption">{{ caption }}</figcaption>
  </figure>
</template>

<style scoped>
.tx-shot-wrap {
  margin: 18px 0 22px;
}

.tx-shot-frame {
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--tx-surface-elevated);
  overflow: hidden;
  box-shadow: var(--tx-panel-shadow);
}

.tx-shot-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 28px;
  padding: 0 12px;
  background: #1b222c;
  border-bottom: 1px solid rgba(208, 224, 234, 0.14);
}

.tx-shot-dots {
  display: inline-flex;
  gap: 5px;
}

.tx-shot-dots span {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: rgba(208, 224, 234, 0.28);
}

.tx-shot-title {
  font-size: 11px;
  color: #a8b7c2;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tx-shot-stage {
  position: relative;
  background: #ffffff;
}

.tx-shot-img {
  display: block;
  width: 100%;
  height: auto;
  margin: 0;
}

.tx-shot-pin {
  position: absolute;
  transform: translate(-50%, -50%);
  width: 24px;
  height: 24px;
  padding: 0;
  border-radius: 999px;
  border: 2px solid #ffffff;
  background: var(--tx-pin-bg);
  color: var(--tx-pin-ink);
  font-family: var(--tx-font-mono);
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  box-shadow: 0 0 0 4px var(--tx-pin-ring);
  transition:
    transform 140ms var(--tx-ease-standard),
    background-color 140ms var(--tx-ease-standard),
    box-shadow 140ms var(--tx-ease-standard);
  z-index: 2;
}

.tx-shot-pin:hover,
.tx-shot-pin.active {
  transform: translate(-50%, -50%) scale(1.14);
  background: var(--tx-pin-active-bg);
  color: #ffffff;
  box-shadow: 0 0 0 6px var(--tx-pin-active-ring);
  z-index: 3;
}

.tx-shot-legend {
  display: grid;
  grid-template-columns: 1fr;
  gap: 8px;
  margin-top: 10px;
}

@media (min-width: 640px) {
  .tx-shot-legend {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.tx-legend-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
  text-align: left;
  cursor: pointer;
  transition:
    border-color 120ms var(--tx-ease-standard),
    background-color 120ms var(--tx-ease-standard);
}

.tx-legend-item:hover,
.tx-legend-item.active {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
}

.tx-legend-num {
  flex-shrink: 0;
  width: 22px;
  height: 22px;
  margin-top: 1px;
  border-radius: 999px;
  background: var(--tx-pin-bg);
  color: var(--tx-pin-ink);
  font-size: 11.5px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: background-color 120ms var(--tx-ease-standard);
}

.tx-legend-item:hover .tx-legend-num,
.tx-legend-item.active .tx-legend-num {
  background: var(--tx-pin-active-bg);
  color: #ffffff;
}

.tx-legend-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.tx-legend-title {
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--vp-c-text-1);
}

.tx-legend-desc {
  font-size: 12.5px;
  font-weight: 400;
  line-height: 1.5;
  color: var(--vp-c-text-2);
}

.tx-shot-caption {
  margin: 8px 2px 0;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--vp-c-text-3);
}
</style>
