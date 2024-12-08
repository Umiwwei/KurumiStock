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
          <template v-for="(position, index) in positions" :key="index">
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
                      @click="deletePosition(position.positionId)"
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
  name: "PositionManagement",
  props: {
    widgetClasses: String,
  },
  setup() {
    const checkedRows = ref<Array<number>>([]);
    const positions = ref<Array<any>>([]);
    const statistics = ref<any>(null);

    // 模拟用户ID，实际情况下可以从登录信息中获取
    const userId = 1;

    // 在组件挂载后获取持仓数据
    onMounted(() => {
      fetchPositions(userId);
    });

    // 获取持仓数据
    const fetchPositions = async (userId: number) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/user_positions/user/${userId}`);
        positions.value = response.data;
        calculateStatistics(response.data);  // 更新统计信息
      } catch (error) {
        console.error("Error fetching positions:", error);
      }
    };

    // 删除持仓记录
    const deletePosition = async (positionId: number) => {
      try {
        await axios.delete(`http://localhost:8080/api/user_positions/${positionId}`);
        positions.value = positions.value.filter(position => position.positionId !== positionId);
      } catch (error) {
        console.error("Error deleting position:", error);
      }
    };

    // 导出持仓数据
    const exportData = async () => {
      try {
        const response = await axios.get(`http://localhost:8080/api/user_positions/export/${userId}`);
        alert(response.data);  // 显示导出成功的消息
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

    return {
      positions,
      checkedRows,
      deletePosition,
      exportData,
      statistics,
      showStatistics,
      printTable,
      toggleSelectAll,
    };
  },
});
</script>


