<script lang="ts">
import { defineComponent } from 'vue';
import PickStockManagement from '@/components/widgets/charts/PickStockManagementWidget.vue';  // 引入自选管理组件

export default defineComponent({
  name: 'PockStockManagement',
  components: {
    PickStockManagement,  // 注册自选管理组件
  },
});
</script>

<template>
  <div class="pock-stock-management">
    <!-- 主界面的标题 -->
    <div class="header">
      <h1>自选股票管理</h1>
    </div>

    <!-- 引入自选管理组件 -->
    <PickStockManagement widgetClasses="custom-widget" />
  </div>
</template>

<style scoped lang="scss">
.pock-stock-management {
  padding: 20px;

  .header {
    margin-bottom: 20px;

    h1 {
      font-size: 2rem;
      font-weight: bold;
    }

    p {
      font-size: 1rem;
      color: #6c757d;
    }
  }

  .custom-widget {
    padding: 15px;
    border-radius: 8px;
  }
}
</style>
