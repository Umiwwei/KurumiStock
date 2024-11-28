<template>
  <div class="row g-5 g-xl-8">
    <div class="col-xl-8"></div>
    <!-- 查询相应的股票代码信息 -->
    <div class="col-xl-2">
      <!--begin::Input group-->
      <div class="form-floating mb-7">
        <input type="text" class="form-control" id="stock_number" placeholder="name@example.com" v-model="stockNumber"/>
        <label for="floatingInput">Stock_number</label>
      </div>
      <!--end::Input group-->
    </div>
    <div class="col-xl-2">
      <a href="#" class="btn btn-light-primary" @click="query">查询</a>
    </div>
  </div>
  <!--begin::Input group-->

  <!--end::Input group-->
  <!--begin::Row-->
  <div class="row g-5 g-xl-8">
    <div class="col-xl-6">
      <ChartsWidget3 widget-classes="card-xl-stretch mb-xl-8"></ChartsWidget3>
    </div>
    <div class="col-xl-6">
      <ChartsWidget4 widget-classes="card-xl-stretch mb-xl-8"></ChartsWidget4>
    </div>
  </div>
  <!--end::Row-->
</template>

<script lang="ts">
import { defineComponent, ref } from "vue";
import ChartsWidget3 from "@/components/widgets/charts/Widget3.vue";
import ChartsWidget4 from "@/components/widgets/charts/Widget4.vue";
import axios from "axios";

export default defineComponent({
  name: "widgets-chart",
  components: {
    ChartsWidget3,
    ChartsWidget4,
  },
  setup() {
    // 创建一个响应式数据来存储股票代码
    const stockNumber = ref("");

    // query 函数
    const query = () => {
      if (stockNumber.value) {
        console.log(`查询股票代码: ${stockNumber.value}`);
        let url="/stock_data/" + stockNumber.value;
        axios.get(url)
          .then(res=>{
            console.log(res);
          })
          .catch(err=>{
            console.log((err));
          })
        // 这里可以添加实际的查询逻辑，例如 API 请求
      } else {
        alert("请输入股票代码");
      }
    };

    return {
      stockNumber, // 将 stockNumber 绑定到模板中的输入框
      query, // 将 query 方法暴露给模板
    };
  },
});
</script>
