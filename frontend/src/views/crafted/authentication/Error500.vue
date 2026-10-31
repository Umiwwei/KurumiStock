<template>
  <el-card class="kc-error-card" shadow="never">
    <el-result icon="error" title="500" sub-title="服务器出错了">
      <template #extra>
        <p class="kc-error-card__desc">服务暂时不可用，请稍后再试。</p>
        <el-button type="primary" @click="router.push('/')">返回首页</el-button>
      </template>
    </el-result>
  </el-card>
</template>

<script lang="ts">
export default { name: "error-500" };
</script>

<script setup lang="ts">
import { useRouter } from "vue-router";

const router = useRouter();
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
