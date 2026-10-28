<template>
  <!-- 历史交易记录管理 -->
  <div class="card" :class="widgetClasses">
    <!-- Header -->
    <div class="card-header border-0 pt-5 row">
      <div class="col-6">
        <h3 class="card-title align-items-start flex-column">
          <span class="card-label fw-bold fs-3 mb-1">历史交易记录</span>
          <span class="text-muted mt-1 fw-semibold fs-7">Manage your trade history</span>
        </h3>
      </div>
      <div class="col-2">
        <button class="btn btn-primary" @click="exportTradeRecords">导出交易记录</button>
      </div>
      <div class="col-2">
        <button class="btn btn-info" @click="printTradeTable">打印交易记录</button>
      </div>
      <div class="col-1">
        <button class="btn btn-success" @click="showStatistics">统计</button>
      </div>
      <div class="col-1">
        <button class="btn btn-success" @click="sortByAmountDescending">排序</button>
      </div>
    </div>

    <!-- Body -->
    <div class="card-body py-3">
      <!-- Statistics -->
      <div v-if="statistics">
        <h5>统计信息</h5>
        <p>交易记录总数: {{ statistics.totalTradeRecords }}</p>
      </div>

      <!--begin::Table container-->
      <div class="table-responsive">
        <table class="table table-row-dashed table-row-gray-300 align-middle gs-0 gy-4" ref="tradeTable">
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
            <th class="min-w-150px">交易内容</th>
            <th class="min-w-140px">交易数量</th>
            <th class="min-w-140px">交易单价</th>
            <th class="min-w-140px">交易总金额</th>
            <th class="min-w-140px">交易类型</th>


            <th class="min-w-140px">
              <div @click="sortData('tradeTime')" class="sortable-column">
                交易时间
                <span v-if="sortBy === 'tradeTime'">
                    <i :class="sortOrder === 'asc' ? 'bi bi-sort-down' : 'bi bi-sort-up'"></i>
                  </span>
              </div>
            </th>
            <th class="min-w-100px text-end">操作</th>
          </tr>
          </thead>

          <tbody>
          <template v-for="(tradeRecord, index) in paginatedTradeList" :key="index">
            <tr>
              <td>
                <div class="form-check form-check-sm form-check-custom form-check-solid">
                  <input
                      class="form-check-input widget-9-check"
                      type="checkbox"
                      :checked="checkedRows.includes(index)"
                      @change="toggleSelection(index)"
                  />
                </div>
              </td>
              <td>
                <span class="text-gray-900 fw-bold fs-6">{{ tradeRecord.symbol }}</span>
              </td>
              <td>
                <span class="text-gray-900 fw-bold fs-6">{{ tradeRecord.quantity }} units</span>
              </td>
              <td>
                <span class="text-gray-900 fw-bold fs-6">{{ tradeRecord.price }} 元</span>
              </td>
              <td>
                <span class="text-gray-900 fw-bold fs-6">{{ tradeRecord.totalValue }} 元</span>
              </td>
              <td>
                <span class="text-gray-900 fw-bold fs-6">{{ tradeRecord.tradeType + '_' + tradeRecord.orderType }}</span>
              </td>
              <td>
                <span class="text-muted fw-semibold fs-6">{{ tradeRecord.tradeTime }}</span>
              </td>

              <td class="text-end">
                <div class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1">
                  <KTIcon
                      icon-name="trash"
                      icon-class="fs-3"
                      @click="deleteTradeRecord(tradeRecord.tradeId)"
                  />
                </div>
              </td>
            </tr>
          </template>
          </tbody>
        </table>
      </div>

      <!-- Pagination -->
      <div class="pagination-container">
        <button :disabled="currentPage === 1" @click="changePage(currentPage - 1)">上一页</button>
        <span>第 {{ currentPage }} 页</span>
        <button :disabled="currentPage * itemsPerPage >= tradeList.length" @click="changePage(currentPage + 1)">下一页</button>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref, onMounted, computed } from "vue";
import axios from "axios";
import { useAuthStore } from "@/stores/auth";
import JwtService from "@/core/services/JwtService";

export default defineComponent({
  name: "TradeHistoryManagement",
  props: {
    widgetClasses: String,
  },
  setup() {
    const checkedRows = ref<Array<number>>([]); // 用来存储勾选项的索引
    const tradeList = ref<Array<any>>([]);  // 存储交易记录列表
    const statistics = ref<any>(null);  // 存储统计信息

    // 分页控制
    const currentPage = ref<number>(1);
    const itemsPerPage = ref(8);
    const sortBy = ref<string>("tradeTime");
    const sortOrder = ref<string>("asc");

    // 获取用户ID
    const userId = JwtService.getUserId();

    // 在组件挂载后获取交易记录数据
    onMounted(() => {
      fetchTradeRecords(userId);
    });

    // 获取交易记录数据
    const fetchTradeRecords = async (userId: string | null) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/trade-records/user/${userId}`);

        tradeList.value = response.data;
        calculateStatistics(response.data);  // 更新统计信息
      } catch (error) {
        console.error("Error fetching trade records:", error);
      }
    };

    // 删除交易记录
    const deleteTradeRecord = async (tradeId: number) => {
      try {
        await axios.delete(`http://localhost:8080/api/trade-records/${tradeId}`);
        tradeList.value = tradeList.value.filter(record => record.tradeId !== tradeId);
      } catch (error) {
        console.error("Error deleting trade record:", error);
      }
    };

    // 导出交易记录
    const exportTradeRecords = async () => {
      try {
        // 获取选中的交易记录 ID
        const selectedIds = selectedTradeRecords.value.map(record => record.tradeId);
        if (selectedIds.length === 0) {
          alert("请选择要导出的交易记录");
          return;
        }

        // 调用导出接口
        const response = await axios.get(`http://localhost:8080/api/trade-records/export`, {
          params: {
            tradeIds: selectedIds.join(','), // 将数组转换为逗号分隔的字符串
          },
          responseType: 'blob', // 确保正确处理二进制响应
        });

        // 处理文件下载
        const url = window.URL.createObjectURL(new Blob([response.data]));
        const link = document.createElement('a');
        link.href = url;
        link.setAttribute('download', 'trade_records.txt'); // 设置下载文件名
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
      } catch (error) {
        console.error("Error exporting trade records:", error);
        alert("导出失败，请稍后重试");
      }
    };

    // 统计功能
    const calculateStatistics = (tradeRecords: Array<any>) => {

      const totalTradeRecords = tradeRecords.length;
      statistics.value = {
        totalTradeRecords,
      };
    };

    const showStatistics = () => {
      calculateStatistics(tradeList.value);  // 传入 tradeList 数据来计算统计信息
    };


    // 打印交易记录
    const printTradeTable = () => {
      const printWindow = window.open('', '', 'height=600,width=800');

      // 构建交易记录数据的表格内容
      let tableContent = `
        <h2>交易记录列表</h2>
        <table border="1" style="width: 100%; border-collapse: collapse; text-align: left;">
          <thead>
            <tr>
              <th>交易ID</th>
              <th>交易内容</th>
              <th>交易类型</th>
              <th>交易数量</th>
              <th>交易单价</th>
              <th>交易总金额</th>
              <th>交易时间</th>
            </tr>
          </thead>
          <tbody>
      `;

      tradeList.value.forEach((trade) => {
        tableContent += `
          <tr>
            <td>${trade.tradeId}</td>
            <td>${trade.symbol}</td>
            <td>${trade.quantity}</td>
            <td>${trade.price}</td>
            <td>${trade.totalValue}</td>
            <td>${trade.tradeType}</td>
            <td>${trade.tradeTime}</td>
          </tr>
        `;
      });

      tableContent += `</tbody></table>`;

      // 打开打印窗口并写入 HTML 内容
      if (printWindow) {
        printWindow.document.write('<html><head><title>交易记录</title></head><body>');
        printWindow.document.write(tableContent);  // 表格内容
        printWindow.document.write('</body></html>');
        printWindow.document.close();
        printWindow.print(); // 打印
      }
    };

    // 全选/全不选
    const toggleSelectAll = () => {
      if (checkedRows.value.length === tradeList.value.length) {
        checkedRows.value = [];
      } else {
        checkedRows.value = tradeList.value.map((_, index) => index);
      }
    };

    // 单选勾选项
    const toggleSelection = (index: number) => {
      if (checkedRows.value.includes(index)) {
        checkedRows.value = checkedRows.value.filter(i => i !== index);
      } else {
        checkedRows.value.push(index);
      }
    };

    // 获取已勾选的交易记录
    const selectedTradeRecords = computed(() => {
      return checkedRows.value.map((index) => tradeList.value[index]);
    });

    // 获取分页后的交易记录列表
    const paginatedTradeList = computed(() => {
      const start = (currentPage.value - 1) * itemsPerPage.value;
      const end = start + itemsPerPage.value;
      return tradeList.value.slice(start, end);
    });

    // 改变页码
    const changePage = (page: number) => {
      if (page < 1 || page > Math.ceil(tradeList.value.length / itemsPerPage.value)) return;
      currentPage.value = page;
    };

    // 排序数据
    const sortData = (column: string) => {
      sortOrder.value = (sortBy.value === column && sortOrder.value === "asc") ? "desc" : "asc";
      sortBy.value = column;
      tradeList.value.sort((a, b) => {
        if (a[column] < b[column]) return sortOrder.value === "asc" ? -1 : 1;
        if (a[column] > b[column]) return sortOrder.value === "asc" ? 1 : -1;
        return 0;
      });
    };
    const sortByAmountDescending = () => {
      sortBy.value = 'totalValue';  // 根据 total_value 排序
      sortOrder.value = (sortOrder.value === 'asc' ? 'desc' : 'asc');

      tradeList.value.sort((a, b) => {
        const valueA = a.totalValue || 0; // 获取 total_value 字段
        const valueB = b.totalValue || 0;
        if (valueA < valueB) return sortOrder.value === 'asc' ? 1 : -1;
        if (valueA > valueB) return sortOrder.value === 'asc' ? -1 : 1;
        return 0;
      });
    };


    return {
      tradeList,
      checkedRows,
      deleteTradeRecord,
      exportTradeRecords,
      statistics,
      currentPage,
      itemsPerPage,
      sortBy,
      sortOrder,
      fetchTradeRecords,
      printTradeTable,
      showStatistics,
      toggleSelectAll,
      toggleSelection,
      selectedTradeRecords,
      paginatedTradeList,
      changePage,
      sortData,
      sortByAmountDescending,
    };
  },
});
</script>

<style scoped>
.sortable-column {
  cursor: pointer;
}

.sortable-column i {
  margin-left: 5px;
}
</style>
