<template>
  <el-dropdown trigger="click" @command="onCommand">
    <button type="button" class="kc-user-trigger" aria-label="用户菜单">
      <KcAvatar :name="displayName" :size="34" />
      <span class="kc-user-trigger__name">{{ displayName }}</span>
      <el-icon class="kc-user-trigger__arrow"><ArrowDown /></el-icon>
    </button>
    <template #dropdown>
      <div class="kc-user-card">
        <KcAvatar :name="displayName" :size="40" />
        <div class="kc-user-card__text">
          <div class="kc-user-card__name">
            {{ displayName }}
            <el-tag v-if="auth.user.admin" size="small" type="success"
              >管理员</el-tag
            >
          </div>
          <div class="kc-user-card__email">{{ auth.user.email }}</div>
        </div>
      </div>
      <el-dropdown-menu>
        <el-dropdown-item command="/portfolio" :icon="Wallet"
          >我的持仓</el-dropdown-item
        >
        <el-dropdown-item command="/forum?mine=1" :icon="ChatLineSquare"
          >我的帖子</el-dropdown-item
        >
        <el-dropdown-item command="/notes" :icon="Notebook"
          >我的笔记</el-dropdown-item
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
  ChatLineSquare,
  Notebook,
  SwitchButton,
  Wallet,
} from "@element-plus/icons-vue";
import KcAvatar from "@/components/ui/KcAvatar.vue";
import { useAuthStore } from "@/stores/auth";

const auth = useAuthStore();
const router = useRouter();

const displayName = computed(() => auth.user.name || auth.user.email || "用户");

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
  padding: 3px 8px 3px 3px;
  border: none;
  border-radius: 24px;
  background: transparent;
  color: var(--kc-text);
  font: inherit;
  cursor: pointer;

  &:hover {
    background: var(--kc-surface-hover);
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
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 16px 12px;
  min-width: 240px;
  border-bottom: 1px solid var(--kc-border);

  &__text {
    min-width: 0;
  }

  &__name {
    display: flex;
    align-items: center;
    gap: 6px;
    font-weight: 600;
    color: var(--kc-text);
  }

  &__email {
    margin-top: 2px;
    font-size: 12px;
    color: var(--kc-text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
  }
}
</style>
