<template>
  <el-dropdown trigger="click" @command="theme.setThemeMode">
    <el-button circle text class="kc-header-icon-btn" aria-label="切换明暗主题">
      <el-icon :size="18">
        <Moon v-if="theme.resolved === 'dark'" />
        <Sunny v-else />
      </el-icon>
    </el-button>
    <template #dropdown>
      <el-dropdown-menu>
        <el-dropdown-item
          v-for="opt in options"
          :key="opt.value"
          :command="opt.value"
          :class="{ 'is-current': theme.mode === opt.value }"
        >
          <el-icon><component :is="opt.icon" /></el-icon>{{ opt.label }}
        </el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<script setup lang="ts">
import { Monitor, Moon, Sunny } from "@element-plus/icons-vue";
import { useThemeStore, type ThemeMode } from "@/stores/theme";

const theme = useThemeStore();
const options: { value: ThemeMode; label: string; icon: typeof Sunny }[] = [
  { value: "light", label: "浅色", icon: Sunny },
  { value: "dark", label: "深色", icon: Moon },
  { value: "system", label: "跟随系统", icon: Monitor },
];
</script>

<style scoped>
.is-current {
  color: var(--el-color-primary);
  font-weight: 600;
}
</style>
