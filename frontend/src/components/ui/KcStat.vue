<template>
  <div class="kc-stat">
    <span v-if="icon" class="kc-stat__icon" :class="`kc-stat__icon--${tone}`">
      <el-icon :size="20"><component :is="icon" /></el-icon>
    </span>
    <div class="kc-stat__main">
      <div class="kc-stat__label">{{ label }}</div>
      <el-skeleton v-if="loading" :rows="0" animated class="kc-stat__skeleton">
        <template #template><el-skeleton-item variant="h3" /></template>
      </el-skeleton>
      <div v-else class="kc-stat__value kc-num">
        <slot>{{ value ?? "—" }}</slot>
      </div>
      <div v-if="hint || $slots.hint" class="kc-stat__hint">
        <slot name="hint">{{ hint }}</slot>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { Component } from "vue";

// 指标卡：左侧带色块图标，右侧标签、数值、补充说明
withDefaults(
  defineProps<{
    label: string;
    value?: string | number | null;
    hint?: string;
    icon?: Component;
    tone?: "brand" | "info" | "warning" | "violet" | "rise" | "neutral";
    loading?: boolean;
  }>(),
  { tone: "brand" }
);
</script>

<style scoped lang="scss">
.kc-stat {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 18px 20px;
  min-width: 0;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  box-shadow: var(--kc-shadow);

  &__icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    width: 42px;
    height: 42px;
    border-radius: 10px;

    &--brand {
      color: var(--kc-brand);
      background: var(--kc-brand-soft);
    }

    &--info {
      color: var(--kc-info);
      background: var(--kc-info-soft);
    }

    &--warning {
      color: var(--kc-warning);
      background: var(--kc-warning-soft);
    }

    &--violet {
      color: var(--kc-violet);
      background: var(--kc-violet-soft);
    }

    &--rise {
      color: var(--kc-rise);
      background: var(--kc-rise-soft);
    }

    &--neutral {
      color: var(--kc-text-muted);
      background: var(--kc-surface-hover);
    }
  }

  &__main {
    flex: 1;
    min-width: 0;
  }

  &__label {
    font-size: 13px;
    color: var(--kc-text-muted);
  }

  &__value {
    margin-top: 4px;
    font-size: 22px;
    font-weight: 700;
    line-height: 1.3;
    color: var(--kc-text);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__skeleton {
    margin-top: 6px;
  }

  &__hint {
    margin-top: 4px;
    font-size: 12px;
    color: var(--kc-text-faint);
  }
}

@media (max-width: 767px) {
  .kc-stat {
    padding: 14px;

    &__icon {
      display: none;
    }

    &__value {
      font-size: 17px;
    }
  }
}
</style>
