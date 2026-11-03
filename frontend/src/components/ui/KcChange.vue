<template>
  <span class="kc-change kc-num" :class="cls">
    <template v-if="value == null || Number.isNaN(value)">—</template>
    <template v-else>{{ text }}</template>
  </span>
</template>

<script setup lang="ts">
import { computed } from "vue";

// 涨跌数值：正数红色带 +，负数绿色（A 股习惯），percent 时加 %
const props = withDefaults(
  defineProps<{ value?: number | null; percent?: boolean; digits?: number }>(),
  { digits: 2 }
);

const cls = computed(() => {
  if (props.value == null || props.value === 0) return "";
  return props.value > 0 ? "kc-rise" : "kc-fall";
});

const text = computed(() => {
  const v = props.value as number;
  const sign = v > 0 ? "+" : "";
  return `${sign}${v.toFixed(props.digits)}${props.percent ? "%" : ""}`;
});
</script>

<style scoped>
.kc-change {
  font-weight: 600;
}
</style>
