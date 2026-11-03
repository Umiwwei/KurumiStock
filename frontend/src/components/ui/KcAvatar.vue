<template>
  <span
    class="kc-avatar"
    :style="{
      width: `${size}px`,
      height: `${size}px`,
      fontSize: `${Math.round(size * 0.42)}px`,
      background: showImage ? undefined : palette.bg,
      color: palette.fg,
    }"
    :title="name"
  >
    <!-- 头像地址可能是外站：不带 Referer，不让对方知道是从哪个页面看的 -->
    <img
      v-if="showImage"
      :src="src"
      :alt="name"
      referrerpolicy="no-referrer"
      @error="broken = true"
    />
    <template v-else>{{ initial }}</template>
  </span>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";

// 用户头像：有图片地址就显示图片，否则按名字生成固定颜色的首字头像
const props = withDefaults(
  defineProps<{ name?: string; src?: string; size?: number }>(),
  { name: "", size: 36 }
);

const PALETTES = [
  { bg: "var(--kc-brand-soft)", fg: "var(--kc-brand)" },
  { bg: "var(--kc-info-soft)", fg: "var(--kc-info)" },
  { bg: "var(--kc-violet-soft)", fg: "var(--kc-violet)" },
  { bg: "var(--kc-warning-soft)", fg: "var(--kc-warning)" },
  { bg: "var(--kc-rise-soft)", fg: "var(--kc-rise)" },
];

// 图片地址失效时退回首字头像
const broken = ref(false);
watch(
  () => props.src,
  () => (broken.value = false)
);
const showImage = computed(() => !!props.src && !broken.value);

const initial = computed(() =>
  (props.name.trim().charAt(0) || "?").toUpperCase()
);
const palette = computed(() => {
  let hash = 0;
  for (const ch of props.name) hash = (hash * 31 + ch.charCodeAt(0)) | 0;
  return PALETTES[Math.abs(hash) % PALETTES.length];
});
</script>

<style scoped lang="scss">
.kc-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  border-radius: 50%;
  overflow: hidden;
  font-weight: 600;
  line-height: 1;
  user-select: none;

  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
}
</style>
