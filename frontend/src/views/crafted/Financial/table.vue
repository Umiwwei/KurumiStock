<template>
  <!--begin::Row-->
  <div class="row g-5 g-xl-8">
    <div class="col-xl-6">
      <ChartsWidget2 widget-classes="card-xl-stretch mb-xl-8"></ChartsWidget2>
    </div>
    <div class="col-xl-6">
      <ChartsFinancialWidget1 widget-classes="card-xl-stretch mb-xl-8"></ChartsFinancialWidget1>
    </div>
  </div>
  <div class="row g-5 g-xl-8">
    <div class="col-xl-4">
      <MixedWidget1
          widget-classes="card-xl-stretch mb-xl-8"
          widget-color="primary"
      ></MixedWidget1>
    </div>

  </div>
  <!--end::Row-->



</template>

<script lang="ts">
import { defineComponent, onMounted } from "vue";
import ChartsFinancialWidget1 from "@/components/widgets/charts/FinancialWidget1.vue";
import ChartsWidget2 from "@/components/widgets/charts/Widget2.vue";


import { setCurrentPageBreadcrumbs } from "@/core/helpers/breadcrumb";
import { MenuComponent } from "@/assets/ts/components";
import MixedWidget1 from "@/components/widgets/mixed/Widget1.vue";
import axios from "axios";

axios ({
  method:'GET',
  url:'http://localhost:8081/stock_data/000001',
  headers: {
    Accept: 'application/json'
  },
  data:{}
})
    .then(response => {
      console.log(response.data);  // 处理 JSON 响应数据
    })
    .catch(error => {
      if (error.response) {
        // 请求已发送，服务器返回错误响应
        console.error(error.response.status);
      } else if (error.request) {
        // 请求已发送，但未收到响应
        console.error('No response received');
      } else {
        // 其他错误
        console.error('Error:', error.message);
      }
    });
export default defineComponent({
  name: "widgets-chart",
  components: {
    MixedWidget1,
    ChartsWidget2,
    ChartsFinancialWidget1,
  },
  setup() {
    onMounted(() => {
      setCurrentPageBreadcrumbs("table", ["Financial"]);
      MenuComponent.reinitialization();
    });
  },
});
</script>
