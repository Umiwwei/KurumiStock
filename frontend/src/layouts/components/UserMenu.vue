<template>
  <el-dropdown trigger="click" @command="onCommand">
    <button type="button" class="kc-user-trigger" aria-label="用户菜单">
      <el-avatar :size="36" class="kc-user-trigger__avatar">{{
        initial
      }}</el-avatar>
      <span class="kc-user-trigger__name">{{ displayName }}</span>
      <el-icon class="kc-user-trigger__arrow"><ArrowDown /></el-icon>
    </button>
    <template #dropdown>
      <div class="kc-user-card">
        <div class="kc-user-card__name">{{ displayName }}</div>
        <div class="kc-user-card__email">{{ auth.user.email }}</div>
      </div>
      <el-dropdown-menu>
        <el-dropdown-item command="/tools/users" :icon="User"
          >用户主页</el-dropdown-item
        >
        <el-dropdown-item command="/forum/user-posts" :icon="Document"
          >我的帖子</el-dropdown-item
        >
        <el-dropdown-item command="logout" :icon="SwitchButton" divided
          >退出登录</el-dropdown-item
        >
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRouter } from "vue-router";
import {
  ArrowDown,
  Document,
  SwitchButton,
  User,
} from "@element-plus/icons-vue";
import { useAuthStore } from "@/stores/auth";

const auth = useAuthStore();
const router = useRouter();

const displayName = computed(() => auth.user.name || auth.user.email || "用户");
const initial = computed(() => displayName.value.charAt(0).toUpperCase());

function onCommand(command: string) {
  if (command === "logout") {
    auth.logout();
    router.push({ name: "sign-in" });
  } else {
    router.push(command);
  }
}
</script>

<style scoped lang="scss">
.kc-user-trigger {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px 4px 4px;
  border: none;
  border-radius: 24px;
  background: transparent;
  color: var(--kc-text);
  cursor: pointer;

  &:hover {
    background: var(--kc-surface-muted);
  }

  &__avatar {
    background: var(--kc-brand);
    color: #fff;
    font-weight: 600;
  }

  &__name {
    font-size: 14px;
    font-weight: 500;
    max-width: 140px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__arrow {
    color: var(--kc-text-faint);
  }
}

@media (max-width: 767px) {
  .kc-user-trigger__name,
  .kc-user-trigger__arrow {
    display: none;
  }
}

.kc-user-card {
  padding: 12px 16px 8px;
  min-width: 200px;
  border-bottom: 1px solid var(--el-border-color-lighter);

  &__name {
    font-weight: 600;
    color: var(--el-text-color-primary);
  }

  &__email {
    font-size: 12px;
    color: var(--el-text-color-secondary);
    margin-top: 2px;
  }
}
</style>
