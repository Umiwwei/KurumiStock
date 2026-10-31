<template>
  <el-card class="kc-error-card" shadow="never">
    <el-result icon="warning" title="404" sub-title="页面不存在">
      <template #extra>
        <p class="kc-error-card__desc">
          你访问的地址不存在，可能已经被移动或删除。
        </p>
        <router-link to="/"
          ><el-button type="primary">返回首页</el-button></router-link
        >
      </template>
    </el-result>
  </el-card>
</template>

<script lang="ts">
export default { name: "error-404" };
</script>

<style scoped>
.kc-error-card {
  width: 100%;
  max-width: 560px;
  border-radius: var(--kc-radius);
}

.kc-error-card__desc {
  margin: 0 0 20px;
  color: var(--kc-text-muted);
}
</style>
