<template>
  <el-card class="kc-error-card" shadow="never">
    <el-result icon="warning" title="404" sub-title="页面不存在">
      <template #extra>
        <p class="kc-error-card__desc">
          你访问的地址不存在，可能已经被移动或删除。
        </p>
        <el-button type="primary" @click="router.push('/')">返回首页</el-button>
      </template>
    </el-result>
  </el-card>
</template>

<script lang="ts">
export default { name: "error-404" };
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
