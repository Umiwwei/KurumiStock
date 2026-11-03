<template>
  <apexchart
    :key="theme.resolved"
    :type="type"
    :height="height"
    :series="series"
    :options="merged"
  />
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useThemeStore } from "@/stores/theme";

// ApexCharts 的统一外观：字体、坐标轴、网格、提示框都取主题变量，切换明暗时整张图重绘
const props = withDefaults(
  defineProps<{
    type: string;
    series: unknown[];
    options?: Record<string, any>;
    height?: number | string;
  }>(),
  { options: () => ({}), height: 300 }
);

const theme = useThemeStore();

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
}

function isPlainObject(v: unknown): v is Record<string, any> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function mergeDeep(
  base: Record<string, any>,
  extra: Record<string, any>
): Record<string, any> {
  const out: Record<string, any> = { ...base };
  for (const [k, v] of Object.entries(extra)) {
    out[k] =
      isPlainObject(v) && isPlainObject(out[k]) ? mergeDeep(out[k], v) : v;
  }
  return out;
}

const merged = computed(() => {
  // 依赖 resolved，切换明暗时重新读取变量
  const dark = theme.resolved === "dark";
  const muted = cssVar("--kc-text-faint");
  const border = cssVar("--kc-border");
  const base = {
    chart: {
      fontFamily: "inherit",
      toolbar: { show: false },
      zoom: { enabled: false },
      background: "transparent",
      animations: { enabled: true, speed: 300 },
    },
    theme: { mode: dark ? "dark" : "light" },
    colors: [
      cssVar("--kc-brand"),
      cssVar("--kc-info"),
      cssVar("--kc-violet"),
      cssVar("--kc-warning"),
      cssVar("--kc-rise"),
    ],
    dataLabels: { enabled: false },
    legend: { labels: { colors: muted }, fontSize: "12px" },
    grid: { borderColor: border, strokeDashArray: 4 },
    xaxis: {
      axisBorder: { show: false },
      axisTicks: { show: false },
      labels: { style: { colors: muted, fontSize: "11px" } },
    },
    yaxis: { labels: { style: { colors: muted, fontSize: "11px" } } },
    tooltip: { theme: dark ? "dark" : "light" },
    stroke: { width: 2, curve: "smooth" },
  };
  return mergeDeep(base, props.options);
});
</script>
