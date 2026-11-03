<template>
  <RouterView />
</template>

<script setup lang="ts">
import { onMounted } from "vue";
import { RouterView } from "vue-router";
import { useThemeStore } from "@/stores/theme";

useThemeStore().apply();

onMounted(() => {
  document.body.classList.remove("page-loading");
});
</script>

<style lang="scss">
@import "apexcharts/dist/apexcharts.css";
@import "element-plus/dist/index.css";
@import "element-plus/theme-chalk/dark/css-vars.css";
@import "styles/theme";
@import "styles/page";

#app {
  display: contents;
}
</style>
