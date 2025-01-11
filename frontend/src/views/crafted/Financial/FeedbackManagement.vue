<script lang="ts">
import { defineComponent } from 'vue';
import FeedbackManagement from '@/components/widgets/charts/FeedbackManagementWidget.vue';  // 引入反馈管理组件

export default defineComponent({
  name: 'FeedbackPage',
  components: {
    FeedbackManagement,  // 注册反馈管理组件
  },
});
</script>

<template>
  <div class="feedback-page">
    <!-- 主界面的标题 -->
    <div class="header">
      <h1>反馈管理</h1>
      <p>管理用户的反馈和建议，查看反馈统计信息</p>
    </div>

    <!-- 引入反馈管理组件 -->
    <FeedbackManagement widgetClasses="custom-widget" />
  </div>
</template>

<style scoped lang="scss">
.feedback-page {
  padding: 20px;

  .header {
    margin-bottom: 20px;

    h1 {
      font-size: 2rem;
      font-weight: bold;
      color: #343a40;
    }

    p {
      font-size: 1rem;
      color: #6c757d;
    }
  }

  .custom-widget {
    padding: 15px;
    border-radius: 8px;
    box-shadow: 0 2px 5px rgba(0, 0, 0, 0.1);
    background-color: #f8f9fa;
  }
}
</style>
