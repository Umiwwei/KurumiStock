<template>
  <div class="kc-sidebar" :class="{ 'kc-sidebar--collapsed': collapsed }">
    <router-link to="/dashboard" class="kc-sidebar__brand">
      <BrandLogo :compact="collapsed" />
    </router-link>

    <el-scrollbar class="kc-sidebar__scroll">
      <nav class="kc-sidebar__nav" aria-label="主导航">
        <template v-for="(section, si) in sections" :key="si">
          <div v-if="section.heading && !collapsed" class="kc-sidebar__heading">
            {{ section.heading }}
          </div>
          <div v-else-if="section.heading" class="kc-sidebar__divider" />

          <el-tooltip
            v-for="entry in section.entries"
            :key="entry.route"
            :content="entry.title"
            placement="right"
            :disabled="!collapsed"
          >
            <router-link
              :to="entry.route"
              class="kc-sidebar__link"
              :class="{ 'is-active': isActive(entry.route) }"
              @click="emit('navigate')"
            >
              <el-icon :size="18"><component :is="entry.icon" /></el-icon>
              <span v-if="!collapsed" class="kc-sidebar__label">{{
                entry.title
              }}</span>
            </router-link>
          </el-tooltip>
        </template>
      </nav>
    </el-scrollbar>

    <router-link
      v-if="!collapsed"
      to="/assistant"
      class="kc-sidebar__promo"
      @click="emit('navigate')"
    >
      <el-icon :size="20"><MagicStick /></el-icon>
      <div>
        <strong>问问小祥</strong>
        <span>行情、持仓、新闻都可以问</span>
      </div>
    </router-link>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { MagicStick } from "@element-plus/icons-vue";
import BrandLogo from "@/layouts/components/BrandLogo.vue";
import { menu } from "@/layouts/menu";
import { useAuthStore } from "@/stores/auth";

defineProps<{ collapsed?: boolean }>();
const emit = defineEmits<{ navigate: [] }>();

const route = useRoute();
const auth = useAuthStore();

const sections = computed(() =>
  menu.filter((s) => !s.admin || auth.user.admin)
);

// 帖子详情这类子页面也高亮所属的菜单项
function isActive(path: string): boolean {
  return route.path === path || route.path.startsWith(path + "/");
}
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
  }

  &--collapsed &__brand {
    justify-content: center;
    padding: 0;
  }

  &__scroll {
    flex: 1;
    min-height: 0;
  }

  &__nav {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 4px 12px 16px;
  }

  &--collapsed &__nav {
    padding: 4px 12px 16px;
    align-items: center;
  }

  &__heading {
    padding: 16px 12px 6px;
    font-size: 12px;
    font-weight: 500;
    color: var(--kc-text-faint);
  }

  &__divider {
    width: 24px;
    margin: 10px auto;
    border-top: 1px solid var(--kc-border);
  }

  &__link {
    display: flex;
    align-items: center;
    gap: 12px;
    height: 40px;
    padding: 0 12px;
    border-radius: var(--kc-radius-sm);
    color: var(--kc-text-muted);
    font-weight: 500;
    transition: background 0.15s, color 0.15s;

    &:hover {
      background: var(--kc-surface-hover);
      color: var(--kc-text);
    }

    &.is-active {
      background: var(--kc-brand-soft);
      color: var(--kc-brand);
      font-weight: 600;
    }
  }

  &--collapsed &__link {
    width: 44px;
    justify-content: center;
    padding: 0;
  }

  &__label {
    white-space: nowrap;
  }

  &__promo {
    display: flex;
    align-items: center;
    gap: 12px;
    margin: 12px;
    padding: 14px;
    border-radius: var(--kc-radius);
    background: linear-gradient(140deg, #0f5132 0%, #12a142 60%, #17c653 100%);
    color: #fff;

    strong {
      display: block;
      font-size: 13px;
    }

    span {
      font-size: 12px;
      opacity: 0.85;
    }
  }
}

// 矮屏幕上把位置让给菜单
@media (max-height: 940px) {
  .kc-sidebar__promo {
    display: none;
  }
}
</style>
