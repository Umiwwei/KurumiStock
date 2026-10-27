<template>
  <!--begin::List Widget 1-->
  <div :class="widgetClasses" class="card">
    <!--begin::Body-->
    <div class="card-body p-0">
      <!--begin::Header-->
      <div
          :class="`bg-${widgetColor}`"
          class="px-9 pt-7 card-rounded h-275px w-100"
      >
        <!--begin::Heading-->
        <div class="d-flex flex-stack">
          <h3 class="m-0 text-white fw-bold fs-3">用户的资产</h3>

          <div class="ms-1">
            <!--begin::Menu-->
            <button
                type="button"
                :class="`btn-active-color-${widgetColor}`"
                class="btn btn-sm btn-icon btn-color-white btn-active-white border-0 me-n3"
                data-kt-menu-trigger="click"
                data-kt-menu-placement="bottom-end"
                data-kt-menu-flip="top-end"
            >
              <KTIcon icon-name="category" icon-class="fs-2" />
            </button>
            <Dropdown3></Dropdown3>
            <!--end::Menu-->
          </div>
        </div>
        <!--end::Heading-->

        <!--begin::Balance-->
        <div class="d-flex text-center flex-column text-white pt-8">
          <span class="fw-semibold fs-7">总资产</span>
          <span class="fw-bold fs-2x pt-1">{{ totalAssets }}</span>
        </div>
        <!--end::Balance-->
      </div>
      <!--end::Header-->

      <!--begin::Items-->
      <div
          class="bg-body shadow-sm card-rounded mx-9 mb-9 px-6 py-9 position-relative z-index-1"
          style="margin-top: -100px"
      >
        <!-- 账户余额 -->
        <div class="d-flex align-items-center mb-7">
          <div class="symbol symbol-45px w-40px me-5">
            <span class="symbol-label bg-lighten">
              <KTIcon icon-name="wallet" icon-class="fs-1" />
            </span>
          </div>
          <div class="d-flex align-items-center flex-wrap w-100">
            <div class="mb-1 pe-3 flex-grow-1">
              <a href="#" class="fs-5 text-gray-800 text-hover-primary fw-bold">账户余额</a>
              <div class="text-gray-500 fw-semibold fs-7">当前可用资金</div>
            </div>
            <div class="d-flex align-items-center">
              <div class="fw-bold fs-5 text-gray-800 pe-1">{{ accountBalance }}</div>
            </div>
          </div>
        </div>
      </div>
      <!--end::Items-->
    </div>
    <!--end::Body-->
  </div>
  <!--end::List Widget 1-->
</template>

<script lang="ts">
import { defineComponent, ref, onMounted } from "vue";
import axios from "axios";
import Dropdown3 from "@/components/dropdown/Dropdown3.vue";
import { useAuthStore } from "@/stores/auth"; // 引入用户状态管理

export default defineComponent({
  name: "widget-1",
  components: {
    Dropdown3,
  },
  props: {
    widgetClasses: String,
    widgetColor: String,
    chartHeight: Number,
  },
  setup() {
    const totalAssets = ref(0); // 总资产
    const accountBalance = ref(0); // 账户余额
    const authStore = useAuthStore(); // 获取用户状态
    const userId = authStore.user.api_token; // 获取当前用户ID（登录接口把 userId 放在 api_token 中）

    // 从后端 API 获取用户资产数据
    const fetchUserAssets = async (userId:number) => {
      try {
        const response = await axios.get(`/assets/${userId}`);
        const userAsset = response.data;
        totalAssets.value = userAsset.totalAssets;
        accountBalance.value = userAsset.accountBalance;
      } catch (error) {
        console.error("获取用户资产数据失败:", error);
      }
    };
    // 在组件挂载时获取资产数据
    onMounted(() => {
      console.log("FinancialWidget3.vue 已挂载");
      fetchUserAssets(userId);
    });
    // 暴露一个方法供外部调用
    const updateAssets = (userId: number) => {
      fetchUserAssets(userId);
    };


    return {
      totalAssets,
      accountBalance,
      updateAssets,
    };
  },
});
</script>

<style scoped>
/* 自定义样式 */
.card {
  margin-bottom: 20px;
}

.symbol-label {
  background-color: #f8f9fa;
  border-radius: 50%;
  padding: 10px;
}

.text-gray-800 {
  color: #2d3748;
}

.text-gray-500 {
  color: #718096;
}

.fs-2x {
  font-size: 2rem;
}

.fs-7 {
  font-size: 0.875rem;
}

.fw-bold {
  font-weight: 700;
}

.fw-semibold {
  font-weight: 600;
}

.mb-7 {
  margin-bottom: 1.75rem;
}

.me-5 {
  margin-right: 1.25rem;
}

.pe-1 {
  padding-right: 0.25rem;
}

.px-6 {
  padding-left: 1.5rem;
  padding-right: 1.5rem;
}

.py-9 {
  padding-top: 2.25rem;
  padding-bottom: 2.25rem;
}

.mx-9 {
  margin-left: 2.25rem;
  margin-right: 2.25rem;
}

.mb-9 {
  margin-bottom: 2.25rem;
}

.position-relative {
  position: relative;
}

.z-index-1 {
  z-index: 1;
}

.bg-lighten {
  background-color: rgba(255, 255, 255, 0.1);
}

.bg-body {
  background-color: #ffffff;
}

.shadow-sm {
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1);
}

.card-rounded {
  border-radius: 0.5rem;
}

.h-275px {
  height: 275px;
}

.w-100 {
  width: 100%;
}

.p-0 {
  padding: 0;
}

.px-9 {
  padding-left: 2.25rem;
  padding-right: 2.25rem;
}

.pt-7 {
  padding-top: 1.75rem;
}

.pt-8 {
  padding-top: 2rem;
}

.text-white {
  color: #ffffff;
}

.text-center {
  text-align: center;
}

.flex-column {
  flex-direction: column;
}

.d-flex {
  display: flex;
}

.align-items-center {
  align-items: center;
}

.flex-wrap {
  flex-wrap: wrap;
}

.flex-grow-1 {
  flex-grow: 1;
}

.flex-stack {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.m-0 {
  margin: 0;
}

.ms-1 {
  margin-left: 0.25rem;
}

.me-n3 {
  margin-right: -0.75rem;
}

.mb-1 {
  margin-bottom: 0.25rem;
}

.pe-3 {
  padding-right: 0.75rem;
}

.fs-3 {
  font-size: 1.75rem;
}

.fs-5 {
  font-size: 1.25rem;
}

.fs-1 {
  font-size: 1rem;
}

.text-hover-primary:hover {
  color: #007bff;
}

.text-success {
  color: #28a745;
}

.text-danger {
  color: #dc3545;
}

.text-muted {
  color: #6c757d;
}

.bg-primary {
  background-color: #007bff;
}

.bg-success {
  background-color: #28a745;
}

.bg-danger {
  background-color: #dc3545;
}

.bg-warning {
  background-color: #ffc107;
}

.bg-info {
  background-color: #17a2b8;
}

.bg-light {
  background-color: #f8f9fa;
}

.bg-dark {
  background-color: #343a40;
}

.bg-white {
  background-color: #ffffff;
}

.bg-transparent {
  background-color: transparent;
}
</style>