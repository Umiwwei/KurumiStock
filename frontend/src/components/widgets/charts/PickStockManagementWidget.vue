<template>
  <!--begin::Tables Widget 9-->
  <div class="card" :class="widgetClasses">
    <!--begin::Header-->
    <div class="card-header border-0 pt-5">
      <h3 class="card-title align-items-start flex-column">
        <span class="card-label fw-bold fs-3 mb-1">自选股票管理</span>
        <span class="text-muted mt-1 fw-semibold fs-7">Manage your stock pick list</span>
      </h3>
    </div>
    <!--end::Header-->

    <!--begin::Body-->
    <div class="card-body py-3">
      <!-- Action buttons -->
      <div class="mb-3">
        <button class="btn btn-primary" @click="exportData">导出自选股票数据</button>
        <button class="btn btn-info" @click="printPickStockInfo">打印自选股票数据</button>
        <button class="btn btn-success" @click="showStatistics">统计</button>
        <button class="btn btn-primary" @click="sortPickStocksByImportance">按关注度排序</button>
      </div>

      <!-- Statistics -->
      <div v-if="statistics">
        <h5>统计信息</h5>
        <p>自选股票总数: {{ statistics.totalStocks }}</p>
        <p>平均关注度: {{ statistics.averageImportance }}</p>
      </div>

      <!--begin::Table container-->
      <div class="table-responsive">
        <!--begin::Table-->
        <table class="table table-row-dashed table-row-gray-300 align-middle gs-0 gy-4" ref="positionTable">
          <!--begin::Table head-->
          <thead>
          <tr class="fw-bold text-muted">
            <th class="w-25px">
              <div class="form-check form-check-sm form-check-custom form-check-solid">
                <input
                    class="form-check-input"
                    type="checkbox"
                    @change="toggleSelectAll"
                />
              </div>
            </th>
            <th class="min-w-150px">Stock Number</th>
            <th class="min-w-140px">Pick Time</th>
            <th class="min-w-120px">Importance Rate</th>
            <th class="min-w-100px text-end">Actions</th>
          </tr>
          </thead>
          <!--end::Table head-->

          <!--begin::Table body-->
          <tbody>
          <template v-for="(pickStock, index) in pickStocks" :key="index">
            <tr>
              <td>
                <div class="form-check form-check-sm form-check-custom form-check-solid">
                  <input
                      class="form-check-input widget-9-check"
                      type="checkbox"
                      :value="index"
                      v-model="checkedRows"
                  />
                </div>
              </td>

              <td>
                <span class="text-gray-900 fw-bold fs-6">{{ pickStock.stockNumber }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ pickStock.pickTime }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ pickStock.importanceRate }}</span>
              </td>

              <td class="text-end">
                <div class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1">
                  <KTIcon
                      icon-name="trash"
                      icon-class="fs-3"
                      @click="deletePickStock(pickStock.stockNumber)"
                  />
                </div>
              </td>
            </tr>
          </template>
          </tbody>
          <!--end::Table body-->
        </table>
        <!--end::Table-->
      </div>
      <!--end::Table container-->
    </div>
    <!--end::Body-->
  </div>
  <!--end::Tables Widget 9-->
</template>

<script lang="ts">
import { defineComponent, ref, onMounted } from "vue";
import axios from "axios";

export default defineComponent({
  name: "PickStockManagement",
  props: {
    widgetClasses: String,
  },
  setup() {
    const checkedRows = ref<Array<number>>([]);
    const pickStocks = ref<Array<any>>([]);
    const statistics = ref<any>(null);

    // 模拟用户ID，实际情况下可以从登录信息中获取
    const userId = 1;

    // 在组件挂载后获取自选股票数据
    onMounted(() => {
      fetchPickStocks(userId);
    });

    // 获取自选股票数据
    const fetchPickStocks = async (userId: number) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/user_pick_stock/user/${userId}`);
        pickStocks.value = response.data;
        calculateStatistics(response.data);  // 更新统计信息
      } catch (error) {
        console.error("Error fetching pick stocks:", error);
      }
    };

    // 删除自选股票
    const deletePickStock = async (stockNumber: string) => {
      try {
        await axios.delete(`http://localhost:8080/api/user_pick_stock/${stockNumber}/${userId}`);
        pickStocks.value = pickStocks.value.filter(stock => stock.stockNumber !== stockNumber);
      } catch (error) {
        console.error("Error deleting pick stock:", error);
      }
    };

    // 导出自选股票数据
    const exportData = async () => {
      try {
        const response = await axios.get(`http://localhost:8080/api/user_pick_stock/export/${userId}`);
        alert(response.data);  // 显示导出成功的消息
      } catch (error) {
        console.error("Error exporting data:", error);
      }
    };

    // 统计功能
    const calculateStatistics = (pickStocks: Array<any>) => {
      const totalStocks = pickStocks.length;
      const averageImportance = pickStocks.reduce((sum, stock) => sum + stock.importanceRate, 0) / totalStocks;

      statistics.value = {
        totalStocks,
        averageImportance,
      };
    };
    const showStatistics = () => {
      calculateStatistics(pickStocks.value);  // 传入 pickStocks 数据来计算统计信息
    };


    // 打印自选股票信息
    const printPickStockInfo = () => {
      const printWindow = window.open('', '', 'height=600,width=800');

      // 构建自选股票的表格内容
      let tableContent = `
    <table border="1" style="width: 100%; border-collapse: collapse; text-align: left;">
      <thead>
        <tr>
          <th>Stock Number</th>
          <th>User ID</th>
          <th>Pick Time</th>
          <th>Importance Rate</th>
        </tr>
      </thead>
      <tbody>
  `;

      // 填充自选股票数据
      pickStocks.value.forEach((stock) => {
        tableContent += `
      <tr>
        <td>${stock.stockNumber}</td>
        <td>${stock.userId}</td>
        <td>${stock.pickTime}</td>
        <td>${stock.importanceRate}</td>
      </tr>
    `;
      });

      tableContent += `</tbody></table>`;

      // 打开打印窗口并写入 HTML 内容
      if (printWindow) {
        printWindow.document.write('<html><head><title>自选股票信息</title></head><body>');
        printWindow.document.write('<h2>自选股票信息</h2>');  // 标题
        printWindow.document.write(tableContent);  // 表格内容
        printWindow.document.write('</body></html>');
        printWindow.document.close();
        printWindow.print();  // 打印
      }
    };

    const sortPickStocksByImportance = () => {
      pickStocks.value.sort((a, b) => b.importanceRate - a.importanceRate);  // 降序排序
    };

    // 全选/全不选
    const toggleSelectAll = () => {
      checkedRows.value = checkedRows.value.length === pickStocks.value.length ? [] : pickStocks.value.map((_, index) => index);
    };

    return {
      pickStocks,
      checkedRows,
      deletePickStock,
      exportData,
      statistics,
      printPickStockInfo,
      toggleSelectAll,
      showStatistics,
      sortPickStocksByImportance,
    };
  },
});
</script>
