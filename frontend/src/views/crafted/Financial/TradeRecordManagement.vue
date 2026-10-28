<script lang="ts">
import { defineComponent } from 'vue';
import TradeRecordManagementWidget from '@/components/widgets/charts/TradeRecordManagementWidget.vue'; // 引入交易记录插件
import { useAuthStore } from "@/stores/auth";
import JwtService from "@/core/services/JwtService";
export default defineComponent({
  name: 'TradeRecordManagement',
  components: {
    TradeRecordManagementWidget, // 注册插件组件
  },

  data() {
    const userId = JwtService.getUserId();

    return {
      userId: userId, // 登录用户的 ID
    };
  },
});
</script>

<template>
  <div class="trade-record-management">
    <div class="header">
      <h1>历史交易记录管理</h1>
      <p>管理用户的历史交易记录，查看、导出和打印</p>
    </div>

    <!-- 引入并使用 TradeRecordManagementWidget -->
    <TradeRecordManagementWidget :userId="userId" />
  </div>
</template>

<style scoped lang="scss">
.trade-record-management {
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
}
</style>
