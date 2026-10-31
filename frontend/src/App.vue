<template>
  <RouterView />
</template>

<script setup lang="ts">
import { nextTick, onMounted } from "vue";
import { RouterView } from "vue-router";
import { useThemeStore } from "@/stores/theme";
import { initializeComponents } from "@/core/plugins/keenthemes";

useThemeStore().apply();

onMounted(() => {
  nextTick(() => {
    // 还没迁移的页面里有 Metronic 的 JS 组件，页面迁移完后删掉
    initializeComponents();
    document.body.classList.remove("page-loading");
  });
});
</script>

<style lang="scss">
@import "bootstrap-icons/font/bootstrap-icons.css";
@import "apexcharts/dist/apexcharts.css";
@import "quill/dist/quill.snow.css";
@import "animate.css";
@import "sweetalert2/dist/sweetalert2.css";
@import "nouislider/dist/nouislider.css";
@import "@fortawesome/fontawesome-free/css/all.min.css";
@import "socicon/css/socicon.css";
@import "line-awesome/dist/line-awesome/css/line-awesome.css";
@import "dropzone/dist/dropzone.css";
@import "@vueform/multiselect/themes/default.css";
@import "prism-themes/themes/prism-shades-of-purple.css";

// 还没迁移的页面仍依赖下面这些 Metronic 样式和图标，页面迁移完后整体删除
@import "assets/keenicons/duotone/style.css";
@import "assets/keenicons/outline/style.css";
@import "assets/keenicons/solid/style.css";
@import "assets/sass/plugins";
@import "assets/sass/style";

// Element Plus 和自己的样式放在最后，覆盖上面的旧样式
@import "element-plus/dist/index.css";
@import "element-plus/theme-chalk/dark/css-vars.css";
@import "styles/theme";
@import "styles/page";

#app {
  display: contents;
}
</style>
