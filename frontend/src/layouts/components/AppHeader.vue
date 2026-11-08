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
      <div v-if="parent" class="kc-header__crumb">
        <router-link :to="parent.to">{{ parent.title }}</router-link>
        <el-icon><ArrowRight /></el-icon>
      </div>
      <h1>{{ title }}</h1>
    </div>

    <form class="kc-header__search" role="search" @submit.prevent="goQuote">
      <el-input
        v-model="code"
        :prefix-icon="Search"
        placeholder="输入股票代码，回车看行情"
        maxlength="12"
        clearable
        aria-label="股票代码"
      />
    </form>

    <div class="kc-header__actions">
      <el-badge
        :value="unread"
        :max="99"
        :hidden="unread === 0"
        class="kc-header__notify"
        @click="router.push('/notifications')"
      >
        <el-button
          circle
          text
          class="kc-header-icon-btn"
          aria-label="通知中心"
        >
          <el-icon :size="18"><Bell /></el-icon>
        </el-button>
      </el-badge>
      <ThemeSwitcher />
      <UserMenu />
    </div>
  </header>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  ArrowRight,
  Bell,
  Expand,
  Fold,
  Search,
} from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import ThemeSwitcher from "@/layouts/components/ThemeSwitcher.vue";
import UserMenu from "@/layouts/components/UserMenu.vue";
import { useNotificationUnread } from "@/composables/useNotificationUnread";

defineProps<{ sidebarOpen: boolean }>();
const emit = defineEmits<{ "toggle-sidebar": [] }>();

const route = useRoute();
const router = useRouter();
const code = ref("");
// 未读数由共享 composable 轮询，通知中心里标记已读后角标会立刻更新
const { unread } = useNotificationUnread();

const title = computed(() => (route.meta.pageTitle as string) || "");
// 子页面（帖子详情等）在标题前显示返回上级的链接
const parent = computed(
  () => route.meta.parent as { title: string; to: string } | undefined
);

function goQuote() {
  const value = code.value.trim();
  if (!/^[A-Za-z0-9.]{1,12}$/.test(value)) {
    ElMessage.warning("请输入股票代码，例如 000001");
    return;
  }
  code.value = "";
  router.push({ path: "/trade", query: { code: value } });
}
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
  background: color-mix(in srgb, var(--kc-surface) 88%, transparent);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--kc-border);

  &__title {
    flex: 1;
    min-width: 0;

    h1 {
      font-size: 17px;
      font-weight: 600;
      line-height: 1.3;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
  }

  &__crumb {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    color: var(--kc-text-faint);

    a {
      color: var(--kc-text-muted);

      &:hover {
        color: var(--kc-brand);
      }
    }
  }

  &__search {
    width: 260px;
  }

  &__actions {
    display: flex;
    align-items: center;
    gap: 4px;
  }
}

// 顶栏上的圆形图标按钮（含 ThemeSwitcher 子组件里的）
:deep(.kc-header-icon-btn.el-button) {
  width: 38px;
  height: 38px;
  color: var(--kc-text-muted);

  &:hover {
    color: var(--kc-brand);
  }
}

// 通知角标：外层留一点间距，数字不挤到右侧的主题按钮上
.kc-header__notify {
  display: inline-flex;
  margin-right: 6px;

  :deep(.el-badge__content) {
    font-size: 11px;
  }
}

@media (max-width: 767px) {
  .kc-header {
    padding: 0 12px;
    gap: 8px;

    &__search {
      display: none;
    }
  }
}
</style>
