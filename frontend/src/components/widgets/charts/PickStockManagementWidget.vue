<template>
  <!-- 编辑自选股票弹窗 -->
  <div v-if="showModal" class="modal fade show" style="display: block;" aria-modal="true">
    <div class="modal-dialog">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">编辑自选股票</h5>
          <button type="button" class="btn-close" @click="closeModal"></button>
        </div>
        <div class="modal-body">
          <!-- 股票名称 (只读) -->
          <div class="form-group">
            <label for="stockName">股票名称</label>
            <input
                id="stockName"
                type="text"
                class="form-control"
                v-model="stockToEdit.stockName"
                disabled
            />
          </div>
          <!-- 股票代码 (只读) -->
          <div class="form-group">
            <label for="stockNumber">股票代码</label>
            <input
                id="stockNumber"
                type="text"
                class="form-control"
                v-model="stockToEdit.stockNumber"
                disabled
            />
          </div>
          <!-- 关注度 -->
          <div class="form-group">
            <label for="importanceRate">关注度</label>
            <input
                id="importanceRate"
                type="number"
                class="form-control"
                v-model="stockToEdit.importanceRate"
            />
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary" @click="closeModal">关闭</button>
          <button type="button" class="btn btn-primary" @click="saveStock">保存</button>
        </div>
      </div>
    </div>
  </div>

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
        <p>平均关注度: {{ statistics.averageImportance.toFixed(2) }}</p>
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
            <th class="min-w-150px">Stock Name</th> <!-- 显示股票名称 -->
            <th class="min-w-150px">Stock Number</th>
            <th class="min-w-140px">Pick Time</th>
            <th class="min-w-120px">Importance Rate</th>
            <th class="min-w-120px">Real-time Price</th> <!-- 实时价格列 -->
            <th class="min-w-100px text-end">Actions</th>
          </tr>
          </thead>
          <!--end::Table head-->

          <!--begin::Table body-->
          <tbody>
          <template v-for="(pickStock, index) in paginatedPickStocks" :key="index">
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
                <span class="text-gray-900 fw-bold fs-6">{{ pickStock.stockName }}</span> <!-- 显示股票名称 -->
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

              <td>
                <span class="text-muted fw-semibold fs-6">{{ numberFormat(pickStock.realTimePrice || 'N/A') }}</span>
              </td>

              <td class="text-end">
                <div class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1">
                  <KTIcon
                      icon-name="pencil"
                      icon-class="fs-3"
                      @click="editStock(pickStock)"
                  />
                </div>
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

      <!-- Pagination -->
      <div class="pagination-container">
        <button :disabled="currentPage === 1" @click="changePage(currentPage - 1)">上一页</button>
        <span>第 {{ currentPage }} 页</span>
        <button :disabled="currentPage * itemsPerPage >= pickStocks.length" @click="changePage(currentPage + 1)">下一页</button>
      </div>
    </div>
    <!--end::Body-->
  </div>
  <!--end::Tables Widget 9-->
</template>

<script lang="ts">
import {defineComponent, ref, onMounted, onBeforeUnmount, computed} from "vue";
import axios from "axios";
import { useAuthStore } from "@/stores/auth";

export default defineComponent({
  name: "PickStockManagement",
  props: {
    widgetClasses: String,
  },
  setup() {
    const checkedRows = ref<Array<number>>([]);
    const pickStocks = ref<Array<any>>([]);
    const statistics = ref<any>(null);

    // 分页控制
    const currentPage = ref<number>(1);
    const itemsPerPage = ref<number>(8); // 每页显示8条数据

    // 编辑弹窗控制
    const showModal = ref(false);
    const stockToEdit = ref<any>(null); // 存储当前编辑的股票

    // 模拟用户ID，实际情况下可以从登录信息中获取
    const userId = useAuthStore().user.user_id;

    let intervalId: ReturnType<typeof setInterval> | null = null;
    const stopFetchingStockPrice = () => {
      if (intervalId) {
        clearInterval(intervalId);  // 停止定时任务
        intervalId = null;
      }
    };

    // 在组件挂载后获取自选股票数据
    onMounted(async () => {
      await fetchPickStocks(userId);
      intervalId = setInterval(async () => {
        await fetchPickStocks(userId);
        console.log("update");
      }, 100000);
    });

    onBeforeUnmount(() => {
      stopFetchingStockPrice();
    });

    // 获取自选股票数据
    const fetchPickStocks = async (userId: number) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/user_pick_stock/user/${userId}`);
        pickStocks.value = response.data;

        // 动态获取股票实时数据
        for (let i = 0; i < pickStocks.value.length; i++) {
          const stock = pickStocks.value[i];

          // 获取股票名称
          const stockNameResponse = await fetchStockName(stock.stockNumber);
          if (stockNameResponse) {
            stock.stockName = stockNameResponse;
          }

          // 获取股票实时价格
          const stockData = await fetchRealTimePrice(stock.stockNumber);
          if (stockData != null) {
            stock.realTimePrice = stockData.price;
          }
        }

        calculateStatistics(response.data);  // 更新统计信息
      } catch (error) {
        console.error("Error fetching pick stocks:", error);
      }
    };

    // 获取股票名称
    const fetchStockName = async (stockNumber: string) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/stock_info/${stockNumber}`);
        return response.data;  // 返回股票名称
      } catch (error) {
        console.error('Error fetching stock name:', error);
        return null;  // 如果获取失败，返回 null
      }
    };

    interface StockData {
      o: number     // 开盘价
      h: number     // 最高价
      l: number     // 最低价
      p: number     // 当前价
      v: number     // 成交量
      zf: number    // 振幅
      hs: number    // 换手率
      zd: number    // 涨跌幅
      t: string     // 时间
    }

    const fetchStockData = async (stockCode: string): Promise<StockData | null> => {
      try {
        const response = await axios.get(
            `http://api.biyingapi.com/hsrl/ssjy/${stockCode}/49122FC7-B683-445E-8AA8-608762670D9D`
        );
        return response.data;
      } catch (error) {
        console.error('获取股票数据失败:', error);
        return null;
      }
    };

    const fetchRealTimePrice = async (stockNumber: string) => {
      try {
        const realStockResponse = await fetchStockData(stockNumber);
        if (realStockResponse != null) {
          console.log(`Real-time price for ${stockNumber}: ${realStockResponse.p}`);
          return { price: realStockResponse.p };  // 返回实时价格
        } else {
          console.error(`No real-time price found for stock ${stockNumber}`);
          return { price: 'N/A' };  // 处理没有实时价格的情况
        }
      } catch (error) {
        console.error(`Error fetching real-time price for ${stockNumber}:`, error);
        return { price: 'ERROR' };  // 处理请求失败的情况
      }
    };

    // 格式化数字（用于实时价格）
    const numberFormat = (value: number | string): string => {
      if (typeof value === 'number' || !isNaN(Number(value))) {
        return parseFloat(value.toString()).toFixed(2); // 保留两位小数
      }
      return value.toString();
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
      let tableContent = `
    <table border="1" style="width: 100%; border-collapse: collapse; text-align: left;">
      <thead>
        <tr>
          <th>Stock Number</th>
          <th>Stock Name</th>
          <th>User ID</th>
          <th>Pick Time</th>
          <th>Importance Rate</th>
          <th>Real-time Price</th>
        </tr>
      </thead>
      <tbody>
  `;

      // 填充自选股票数据
      pickStocks.value.forEach((stock) => {
        tableContent += `
      <tr>
        <td>${stock.stockNumber}</td>
        <td>${stock.stockName}</td>
        <td>${stock.userId}</td>
        <td>${stock.pickTime}</td>
        <td>${stock.importanceRate}</td>
        <td>${stock.realTimePrice}</td>  <!-- 显示实时价格 -->
      </tr>
    `;
      });

      tableContent += `</tbody></table>`;

      if (printWindow) {
        printWindow.document.write('<html><head><title>自选股票信息</title></head><body>');
        printWindow.document.write('<h2>自选股票信息</h2>');
        printWindow.document.write(tableContent);
        printWindow.document.write('</body></html>');
        printWindow.document.close();
        printWindow.print();
      }
    };

    const sortPickStocksByImportance = () => {
      pickStocks.value.sort((a, b) => b.importanceRate - a.importanceRate);  // 降序排序
    };

    // 全选/全不选
    const toggleSelectAll = () => {
      checkedRows.value = checkedRows.value.length === pickStocks.value.length ? [] : pickStocks.value.map((_, index) => index);
    };

    // 获取分页后的自选股票列表
    const paginatedPickStocks = computed(() => {
      const start = (currentPage.value - 1) * itemsPerPage.value;
      const end = start + itemsPerPage.value;
      return pickStocks.value.slice(start, end);
    });

    // 改变页码
    const changePage = (page: number) => {
      if (page < 1 || page > Math.ceil(pickStocks.value.length / itemsPerPage.value)) return;
      currentPage.value = page;
    };

    // 编辑自选股票
    const editStock = (stock: any) => {
      stockToEdit.value = { ...stock };  // 复制选中的股票内容到 stockToEdit
      stockToEdit.value.userId = userId;
      showModal.value = true;  // 显示弹窗
    };

    // 保存编辑后的自选股票
    const saveStock = async () => {
      if (stockToEdit.value) {
        try {
          // 发送 PUT 请求更新自选股票内容
          const response = await axios.put(`http://localhost:8080/api/user_pick_stock/${stockToEdit.value.stockNumber}`, stockToEdit.value);

          // 如果返回的状态码为 200，表示更新成功
          if (response.status === 200) {
            // 更新前端列表中的自选股票内容
            const index = pickStocks.value.findIndex(s => s.stockNumber === stockToEdit.value.stockNumber);
            if (index !== -1) {
              pickStocks.value[index] = { ...stockToEdit.value };  // 更新自选股票
            }

            // 关闭弹窗
            showModal.value = false;

            // 给出保存成功的提示
            alert('自选股票已更新成功');
          }
        } catch (error) {
          console.error("Error saving stock:", error);
          alert("保存自选股票时出错，请稍后再试");
        }
      }
    };

    // 关闭弹窗
    const closeModal = () => {
      showModal.value = false;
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
      numberFormat,  // 传递 numberFormat 方法
      currentPage,
      itemsPerPage,
      paginatedPickStocks,
      changePage,
      showModal,
      stockToEdit,
      editStock,
      saveStock,
      closeModal,
    };
  },
});
</script>

<style scoped>
/* 你可以在这里定义自定义样式 */
</style>
