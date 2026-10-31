<template>
  <div class="kc-system">
    <router-view />
  </div>
</template>

<style scoped>
.kc-system {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  padding: 24px;
  background: var(--kc-bg);
}
</style>
