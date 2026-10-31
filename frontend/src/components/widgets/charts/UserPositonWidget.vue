<template>
  <!--begin::Tables Widget 9-->
  <div class="card" :class="widgetClasses">
    <!--begin::Header-->
    <div class="card-header border-0 pt-5">
      <h3 class="card-title align-items-start flex-column">
        <span class="card-label fw-bold fs-3 mb-1">持仓管理</span>
        <span class="text-muted mt-1 fw-semibold fs-7">Manage your stock positions</span>
      </h3>
    </div>
    <!--end::Header-->

    <!--begin::Body-->
    <div class="card-body py-3">
      <!-- Action buttons -->
      <div class="mb-3">
        <button class="btn btn-primary" @click="exportData">导出持仓数据</button>
        <button class="btn btn-info" @click="printTable">打印</button>
        <button class="btn btn-success" @click="showStatistics">统计</button>
      </div>

      <!-- Statistics -->
      <div v-if="statistics">
        <h5>统计信息</h5>
        <p>持仓数量总和: {{ statistics.totalQuantity }}</p>
        <p>总金额: {{ statistics.totalAmount }}</p>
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
            <th class="min-w-150px">Symbol</th>
            <th class="min-w-140px">Quantity</th>
            <th class="min-w-120px">Entry Price</th>
            <th class="min-w-120px">Entry Time</th>
            <th class="min-w-100px text-end">Actions</th>
          </tr>
          </thead>
          <!--end::Table head-->

          <!--begin::Table body-->
          <tbody>
          <template v-for="(position, index) in paginatedPositions" :key="index">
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
                <span class="text-gray-900 fw-bold fs-6">{{ position.symbol }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ position.quantity }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ position.entryPrice }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ position.entryTime }}</span>
              </td>

              <td class="text-end">
                <div class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1">
                  <KTIcon
                      icon-name="trash"
                      icon-class="fs-3"
                      @click="sellPosition(position.positionId, position.symbol, position.quantity)"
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

      <!-- Pagination -->
      <div class="pagination-container">
        <button :disabled="currentPage === 1" @click="changePage(currentPage - 1)">上一页</button>
        <span>第 {{ currentPage }} 页</span>
        <button :disabled="currentPage * itemsPerPage >= positions.length" @click="changePage(currentPage + 1)">下一页</button>
      </div>
    </div>
    <!--end::Body-->
  </div>
  <!--end::Tables Widget 9-->
</template>

<script lang="ts">
import { defineComponent, ref, onMounted, computed } from "vue";
import axios from "axios";
import { useAuthStore } from "@/stores/auth";
import type { FinancialWidget3Instance } from "@/views/crafted/finance/Table.vue";
import JwtService from "@/core/services/JwtService";
export default defineComponent({
  name: "PositionManagement",
  props: {
    widgetClasses: String,
    userDataTableRef: {
      type: Object as () => FinancialWidget3Instance | null, // 使用导入的接口
      required: true,
    },
  },
  setup(props) {
    const checkedRows = ref<Array<number>>([]); // 用来存储勾选项的索引
    const positions = ref<Array<any>>([]); // 存储持仓数据
    const statistics = ref<any>(null); // 存储统计信息
    const currentPage = ref<number>(1); // 当前页
    const itemsPerPage = ref<number>(8); // 每页显示的项目数

    const userId = JwtService.getUserId();

    // 在组件挂载后获取持仓数据
    onMounted(() => {
      fetchPositions(userId);
    });

    // 获取持仓数据
    const fetchPositions = async (userId: string | null) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/user_positions/user/${userId}`);
        positions.value = response.data;
        calculateStatistics(response.data);  // 更新统计信息
      } catch (error) {
        console.error("Error fetching positions:", error);
      }
    };

    // 按市价卖出该持仓的全部股票（持仓只能通过交易修改，成交价由服务端决定）
    const sellPosition = async (positionId: number, symbol: string, quantity: number) => {
      try {
        // 提示用户确认卖出
        const confirmSell = confirm(`确定要卖出所有 ${symbol} 股票吗？`);
        if (!confirmSell) return;

        // 下市价卖单，卖出该持仓记录中的所有股票
        const response = await axios.post(`http://localhost:8080/api/orders/market`, {
          userId: userId,
          symbol: symbol,
          side: "sell",
          quantity: quantity,
        });

        if (response.status === 200) {
          // 卖出成功后，从列表中移除该持仓
          positions.value = positions.value.filter(p => p.positionId !== positionId);
          alert(`已成功卖出 所有${symbol} 股票`);

          // 重新获取持仓数据以更新界面
          fetchPositions(userId);

          // 更新用户资产信息
          if (props.userDataTableRef && props.userDataTableRef.updateAssets) {
            props.userDataTableRef.updateAssets(userId);
          } else {
            console.error("UserDataTableWidgetRef 未正确绑定");
          }
        } else {
          alert("卖出操作失败，请稍后再试");
        }
      } catch (error) {
        console.error("Error selling position:", error);
        alert("卖出操作失败，请稍后再试");
      }
    };

    // 导出持仓数据
    const exportData = async () => {
      try {
        const response = await axios.get(`http://localhost:8080/api/user_positions/export/${userId}`, {
          responseType: 'blob',
        });

        // 处理文件下载
        const url = window.URL.createObjectURL(new Blob([response.data]));
        const link = document.createElement('a');
        link.href = url;
        link.setAttribute('download', `user_positions_${userId}.txt`);
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        window.URL.revokeObjectURL(url);
      } catch (error) {
        console.error("Error exporting data:", error);
      }
    };

    // 统计功能
    const calculateStatistics = (positions: Array<any>) => {
      let totalQuantity = 0;
      let totalAmount = 0;
      positions.forEach((position) => {
        totalQuantity += parseFloat(position.quantity);
        totalAmount += parseFloat(position.quantity) * parseFloat(position.entryPrice);
      });

      statistics.value = {
        totalQuantity,
        totalAmount,
      };
    };

    // 打印功能
    const printTable = () => {
      const printWindow = window.open('', '', 'height=600,width=800');
      const tableContent = document.querySelector('table')?.outerHTML;
      if (printWindow && tableContent) {
        printWindow.document.write('<html><head><title>持仓管理</title></head><body>');
        printWindow.document.write(tableContent);
        printWindow.document.write('</body></html>');
        printWindow.document.close();
        printWindow.print();
      }
    };

    // 全选/全不选
    const toggleSelectAll = () => {
      checkedRows.value = checkedRows.value.length === positions.value.length ? [] : positions.value.map((_, index) => index);
    };

    // 统计显示方法
    const showStatistics = () => {
      calculateStatistics(positions.value);  // 直接调用 calculateStatistics 来更新统计信息
    };

    // 分页后的数据
    const paginatedPositions = computed(() => {
      const start = (currentPage.value - 1) * itemsPerPage.value;
      const end = start + itemsPerPage.value;
      return positions.value.slice(start, end);
    });

    // 改变页码
    const changePage = (page: number) => {
      if (page < 1 || page > Math.ceil(positions.value.length / itemsPerPage.value)) return;
      currentPage.value = page;
    };

    return {
      positions,
      checkedRows,
      sellPosition,
      exportData,
      statistics,
      showStatistics,
      printTable,
      toggleSelectAll,
      paginatedPositions,
      currentPage,
      changePage,
      itemsPerPage,
      fetchPositions,
    };
  },
});
</script>