<template>
  <span class="kc-brand" :class="{ 'kc-brand--compact': compact }">
    <svg class="kc-brand__mark" viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="9" fill="var(--kc-brand)" />
      <rect x="8" y="14" width="4" height="10" rx="1.5" fill="#fff" />
      <rect
        x="14"
        y="8"
        width="4"
        height="16"
        rx="1.5"
        fill="#fff"
        opacity="0.85"
      />
      <rect
        x="20"
        y="11"
        width="4"
        height="13"
        rx="1.5"
        fill="#fff"
        opacity="0.7"
      />
    </svg>
    <span v-if="!compact" class="kc-brand__name">{{ appName }}</span>
  </span>
</template>

<script setup lang="ts">
defineProps<{ compact?: boolean }>();
const appName = import.meta.env.VITE_APP_NAME || "Kurumi";
</script>

<style scoped lang="scss">
.kc-brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--kc-text);
  text-decoration: none;

  &__mark {
    width: 32px;
    height: 32px;
    flex-shrink: 0;
  }

  &__name {
    font-size: 18px;
    font-weight: 700;
    letter-spacing: 0.2px;
    white-space: nowrap;
  }
}
</style>
