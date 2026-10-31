<template>
  <div class="kc-sidebar" :class="{ 'kc-sidebar--collapsed': collapsed }">
    <router-link to="/dashboard" class="kc-sidebar__brand">
      <BrandLogo :compact="collapsed" />
    </router-link>

    <el-scrollbar class="kc-sidebar__scroll">
      <el-menu
        router
        :default-active="activeRoute"
        :collapse="collapsed"
        :collapse-transition="false"
        class="kc-sidebar__menu"
        @select="emit('navigate')"
      >
        <template v-for="(section, si) in menu" :key="si">
          <div v-if="section.heading && !collapsed" class="kc-sidebar__heading">
            {{ section.heading }}
          </div>
          <div v-else-if="section.heading" class="kc-sidebar__divider" />

          <template v-for="entry in section.entries" :key="entry.title">
            <el-menu-item v-if="entry.route" :index="entry.route">
              <el-icon><component :is="entry.icon" /></el-icon>
              <template #title>{{ entry.title }}</template>
            </el-menu-item>

            <el-sub-menu v-else :index="entry.title">
              <template #title>
                <el-icon><component :is="entry.icon" /></el-icon>
                <span>{{ entry.title }}</span>
              </template>
              <el-menu-item
                v-for="link in entry.children"
                :key="link.route"
                :index="link.route"
              >
                {{ link.title }}
              </el-menu-item>
            </el-sub-menu>
          </template>
        </template>
      </el-menu>
    </el-scrollbar>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import BrandLogo from "@/layouts/components/BrandLogo.vue";
import { menu } from "@/layouts/menu";

defineProps<{ collapsed?: boolean }>();
const emit = defineEmits<{ navigate: [] }>();

const route = useRoute();
const menuRoutes = menu.flatMap((s) =>
  s.entries.flatMap((e) =>
    e.route ? [e.route] : (e.children ?? []).map((c) => c.route)
  )
);

// 帖子详情这类不在菜单里的页面，高亮它所属模块里最接近的菜单项
const activeRoute = computed(() => {
  const path = route.path;
  if (menuRoutes.includes(path)) return path;
  const parent =
    route.matched.length > 1
      ? route.matched[route.matched.length - 2].path
      : "";
  return menuRoutes.find((r) => parent && r.startsWith(parent + "/")) ?? path;
});
</script>

<style scoped lang="scss">
.kc-sidebar {
  display: flex;
  flex-direction: column;
  height: 100%;
  width: var(--kc-sidebar-width);
  background: var(--kc-surface);
  border-right: 1px solid var(--kc-border);
  transition: width 0.2s ease;

  &--collapsed {
    width: var(--kc-sidebar-collapsed-width);
  }

  &__brand {
    display: flex;
    align-items: center;
    height: var(--kc-header-height);
    padding: 0 20px;
    flex-shrink: 0;
    text-decoration: none;
  }

  &--collapsed &__brand {
    justify-content: center;
    padding: 0;
  }

  &__scroll {
    flex: 1;
    min-height: 0;
  }

  &__heading {
    padding: 18px 24px 6px;
    font-size: 12px;
    color: var(--kc-text-faint);
    letter-spacing: 0.5px;
  }

  &__divider {
    margin: 10px 16px;
    border-top: 1px solid var(--kc-border);
  }

  &__menu {
    border-right: none;
    padding: 0 12px 16px;
    background: transparent;
    --el-menu-bg-color: transparent;
    --el-menu-hover-bg-color: var(--kc-surface-muted);
    --el-menu-text-color: var(--kc-text-muted);
    --el-menu-active-color: var(--kc-brand);
    --el-menu-item-height: 44px;
    --el-menu-sub-item-height: 40px;
  }

  &--collapsed &__menu {
    padding: 0 8px 16px;
  }

  :deep(.el-menu-item),
  :deep(.el-sub-menu__title) {
    border-radius: 8px;
    margin: 2px 0;
    font-weight: 500;
  }

  :deep(.el-menu-item.is-active) {
    background: var(--kc-brand-soft);
    font-weight: 600;
  }

  :deep(.el-sub-menu .el-menu-item) {
    padding-left: 52px !important;
  }
}
</style>
