<template>
  <!--begin::Tables Widget 9-->
  <div class="card" :class="widgetClasses">
    <!--begin::Header-->
    <div class="card-header border-0 pt-5">
      <h3 class="card-title align-items-start flex-column">
        <span class="card-label fw-bold fs-3 mb-1">挂单管理</span>
        <span class="text-muted mt-1 fw-semibold fs-7">Manage your pending orders</span>
      </h3>
    </div>
    <!--end::Header-->

    <!--begin::Body-->
    <div class="card-body py-3">
      <!--begin::Table container-->
      <div class="table-responsive">
        <!--begin::Table-->
        <table class="table table-row-dashed table-row-gray-300 align-middle gs-0 gy-4" ref="orderTable">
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
            <th class="min-w-150px">股票代码</th>
            <th class="min-w-140px">交易方向</th>
            <th class="min-w-120px">数量</th>
            <th class="min-w-120px">限价</th>
            <th class="min-w-120px">状态</th>
            <th class="min-w-120px">创建时间</th>
            <th class="min-w-100px text-end">操作</th>
          </tr>
          </thead>
          <!--end::Table head-->

          <!--begin::Table body-->
          <tbody>
          <template v-for="(order, index) in paginatedOrders" :key="index">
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
                <span class="text-gray-900 fw-bold fs-6">{{ order.stockNumber }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ order.side === 'buy' ? '买入' : '卖出' }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ order.quantity }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ order.limitPrice }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ order.status === 'pending' ? '挂单中' : '已执行' }}</span>
              </td>

              <td>
                <span class="text-muted fw-semibold fs-6">{{ order.createTime }}</span>
              </td>

              <td class="text-end">
                <div class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1">
                  <KTIcon
                      icon-name="trash"
                      icon-class="fs-3"
                      @click="deleteOrder(order.pendingOrderId)"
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
        <button :disabled="currentPage * itemsPerPage >= orders.length" @click="changePage(currentPage + 1)">下一页</button>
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
import JwtService from "@/core/services/JwtService";

export default defineComponent({
  name: "PendingOrderManagement",
  props: {
    widgetClasses: String,
  },
  setup() {
    const checkedRows = ref<Array<number>>([]); // 用来存储勾选项的索引
    const orders = ref<Array<any>>([]); // 存储挂单数据
    const currentPage = ref<number>(1); // 当前页
    const itemsPerPage = ref<number>(8); // 每页显示的项目数

    // 模拟用户ID，实际情况下可以从登录信息中获取
    const userId = JwtService.getUserId();

    // 在组件挂载后获取挂单数据
    onMounted(() => {
      fetchOrders(userId);
    });

    // 获取挂单数据
    const fetchOrders = async (userId: string | null) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/pending-orders/user/${userId}`);
        orders.value = response.data;
      } catch (error) {
        console.error("Error fetching orders:", error);
      }
    };

    // 删除挂单记录
    const deleteOrder = async (pendingOrderId: number) => {
      try {
        await axios.delete(`http://localhost:8080/api/pending-orders/${pendingOrderId}`);
        orders.value = orders.value.filter(order => order.pendingOrderId !== pendingOrderId);
      } catch (error) {
        console.error("Error deleting order:", error);
      }
    };

    // 全选/全不选
    const toggleSelectAll = () => {
      checkedRows.value = checkedRows.value.length === orders.value.length ? [] : orders.value.map((_, index) => index);
    };

    // 分页后的数据
    const paginatedOrders = computed(() => {
      const start = (currentPage.value - 1) * itemsPerPage.value;
      const end = start + itemsPerPage.value;
      return orders.value.slice(start, end);
    });

    // 改变页码
    const changePage = (page: number) => {
      if (page < 1 || page > Math.ceil(orders.value.length / itemsPerPage.value)) return;
      currentPage.value = page;
    };

    // 暴露刷新数据的方法
    const refreshOrders = () => {
      fetchOrders(userId);
    };
    return {
      orders,
      checkedRows,
      deleteOrder,
      paginatedOrders,
      currentPage,
      changePage,
      itemsPerPage,
      fetchOrders,
      toggleSelectAll,
      refreshOrders, // 暴露刷新方法
    };
  },
});
</script>