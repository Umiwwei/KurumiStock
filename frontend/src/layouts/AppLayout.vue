<template>
  <div class="kc-shell">
    <aside v-if="!isMobile" class="kc-shell__aside">
      <AppSidebar :collapsed="collapsed" />
    </aside>
    <el-drawer
      v-else
      v-model="drawerOpen"
      direction="ltr"
      :size="264"
      :with-header="false"
      class="kc-shell__drawer"
    >
      <AppSidebar @navigate="drawerOpen = false" />
    </el-drawer>

    <div class="kc-shell__main">
      <AppHeader :sidebar-open="sidebarOpen" @toggle-sidebar="toggleSidebar" />
      <main class="kc-shell__content">
        <router-view />
      </main>
      <footer class="kc-shell__footer">© {{ year }} KurumiStock</footer>
    </div>
  </div>
</template>

<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import { useRoute } from "vue-router";
import AppHeader from "@/layouts/components/AppHeader.vue";
import AppSidebar from "@/layouts/components/AppSidebar.vue";
import { reinitializeComponents } from "@/core/plugins/keenthemes";

const COLLAPSED_LS_KEY = "kurumi_sidebar_collapsed";
const mobileQuery = window.matchMedia("(max-width: 991px)");

const isMobile = ref(mobileQuery.matches);
const drawerOpen = ref(false);
const collapsed = ref(readCollapsed());
const year = new Date().getFullYear();

const sidebarOpen = computed(() =>
  isMobile.value ? drawerOpen.value : !collapsed.value
);

function readCollapsed() {
  try {
    return localStorage.getItem(COLLAPSED_LS_KEY) === "1";
  } catch {
    return false;
  }
}

function toggleSidebar() {
  if (isMobile.value) {
    drawerOpen.value = !drawerOpen.value;
    return;
  }
  collapsed.value = !collapsed.value;
  try {
    localStorage.setItem(COLLAPSED_LS_KEY, collapsed.value ? "1" : "0");
  } catch {
    // 记不住也不影响使用
  }
}

function onMediaChange(e: MediaQueryListEvent) {
  isMobile.value = e.matches;
  drawerOpen.value = false;
}

// 还没迁移的页面里有 Metronic 的下拉菜单等 JS 组件，换页后要重新初始化；页面迁移完后删掉
const route = useRoute();
onMounted(() => {
  mobileQuery.addEventListener("change", onMediaChange);
  nextTick(reinitializeComponents);
});
onBeforeUnmount(() => mobileQuery.removeEventListener("change", onMediaChange));
watch(
  () => route.path,
  () => nextTick(reinitializeComponents)
);
</script>

<style scoped lang="scss">
.kc-shell {
  display: flex;
  min-height: 100vh;
  background: var(--kc-bg);

  &__aside {
    position: sticky;
    top: 0;
    height: 100vh;
    flex-shrink: 0;
  }

  &__main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
  }

  &__content {
    flex: 1;
    padding: 24px;
  }

  &__footer {
    padding: 16px 24px;
    font-size: 13px;
    color: var(--kc-text-faint);
  }
}

@media (max-width: 767px) {
  .kc-shell__content {
    padding: 16px 12px;
  }
}
</style>
