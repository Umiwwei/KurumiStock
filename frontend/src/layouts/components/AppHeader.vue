<template>
  <header class="kc-header">
    <el-button
      circle
      text
      class="kc-header-icon-btn"
      :aria-label="sidebarOpen ? '收起侧栏' : '展开侧栏'"
      @click="emit('toggle-sidebar')"
    >
      <el-icon :size="18">
        <Fold v-if="sidebarOpen" />
        <Expand v-else />
      </el-icon>
    </el-button>

    <div class="kc-header__title">
      <h1 v-if="title">{{ title }}</h1>
      <el-breadcrumb v-if="breadcrumbs.length" separator="/">
        <el-breadcrumb-item :to="{ path: '/dashboard' }"
          >首页</el-breadcrumb-item
        >
        <el-breadcrumb-item v-for="(b, i) in breadcrumbs" :key="i">{{
          b
        }}</el-breadcrumb-item>
      </el-breadcrumb>
    </div>

    <div class="kc-header__actions">
      <ThemeSwitcher />
      <UserMenu />
    </div>
  </header>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { Expand, Fold } from "@element-plus/icons-vue";
import ThemeSwitcher from "@/layouts/components/ThemeSwitcher.vue";
import UserMenu from "@/layouts/components/UserMenu.vue";

defineProps<{ sidebarOpen: boolean }>();
const emit = defineEmits<{ "toggle-sidebar": [] }>();

const route = useRoute();
const title = computed(() => (route.meta.pageTitle as string) || "");
const breadcrumbs = computed(() => (route.meta.breadcrumbs as string[]) || []);
</script>

<style scoped lang="scss">
.kc-header {
  position: sticky;
  top: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  gap: 12px;
  height: var(--kc-header-height);
  padding: 0 24px;
  background: var(--kc-surface);
  border-bottom: 1px solid var(--kc-border);

  &__title {
    flex: 1;
    min-width: 0;

    h1 {
      margin: 0 0 4px;
      font-size: 18px;
      font-weight: 600;
      line-height: 1.3;
      color: var(--kc-text);
    }

    :deep(.el-breadcrumb) {
      font-size: 12px;
    }
  }

  &__actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }
}

@media (max-width: 767px) {
  .kc-header {
    padding: 0 12px;

    :deep(.el-breadcrumb) {
      display: none;
    }
  }
}
</style>
