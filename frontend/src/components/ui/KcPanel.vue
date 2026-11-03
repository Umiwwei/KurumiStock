<template>
  <section class="kc-panel" :class="{ 'kc-panel--flush': flush }">
    <header
      v-if="title || $slots.title || $slots.actions"
      class="kc-panel__header"
    >
      <div class="kc-panel__heading">
        <slot name="title">
          <h2 class="kc-panel__title">{{ title }}</h2>
        </slot>
        <p v-if="subtitle" class="kc-panel__subtitle">{{ subtitle }}</p>
      </div>
      <div v-if="$slots.actions" class="kc-panel__actions">
        <slot name="actions" />
      </div>
    </header>
    <div class="kc-panel__body">
      <slot />
    </div>
    <footer v-if="$slots.footer" class="kc-panel__footer">
      <slot name="footer" />
    </footer>
  </section>
</template>

<script setup lang="ts">
// 全站统一的内容卡片：标题、副标题、右上角操作区、正文、底栏。
// flush：正文不留内边距（表格、列表贴边显示）
defineProps<{ title?: string; subtitle?: string; flush?: boolean }>();
</script>

<style scoped lang="scss">
.kc-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  box-shadow: var(--kc-shadow);

  &__header {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    padding: 16px 20px;
    border-bottom: 1px solid var(--kc-border);
  }

  // 标题区不被压缩：放不下时操作区换到下一行，而不是和标题重叠
  &__heading {
    flex: 1 0 auto;
    max-width: 100%;
  }

  &__title {
    font-size: 15px;
    font-weight: 600;
    line-height: 1.4;
  }

  &__subtitle {
    margin-top: 2px;
    font-size: 12px;
    color: var(--kc-text-muted);
  }

  &__actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }

  &__body {
    flex: 1;
    min-width: 0;
    padding: 20px;
  }

  &--flush &__body {
    padding: 0;
  }

  &__footer {
    padding: 12px 20px;
    border-top: 1px solid var(--kc-border);
  }
}

@media (max-width: 767px) {
  .kc-panel__header {
    padding: 14px 16px;
  }

  .kc-panel__body {
    padding: 16px;
  }
}
</style>
