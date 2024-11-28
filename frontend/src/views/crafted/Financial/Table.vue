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
    <div class="col-xl-8">
      <chart-line widget-classes="card-xl-stretch mb-xl-8"
      :input-series="chartData"
      ></chart-line>
    </div>
    <div class="col-xl-4">
      <user-data-table
        widget-classes="card-xl-stretch mb-xl-8"
        widget-color="primary"
      ></user-data-table>
    </div>
  </div>
  <!--end::Row-->
  <div class="row g-5 g-xl-8">
    <div class="col-xl-4">
      <stock-data-overview
        widget-classes="card-xl-stretch mb-xl-8"
        widget-color="primary"
      ></stock-data-overview>
    </div>

  </div>
</template>

<script lang="ts">
import { defineComponent, ref } from "vue";
import ChartLine from "@/components/widgets/charts/FinancialWidget1.vue";
import axios from "axios";
import UserDataTable from "@/components/widgets/chaRts/FinancialWidget3.vue";
import StockDataOverview from "@/components/widgets/charts/FinancialWidget2.vue"
export default defineComponent({
  name: "widgets-chart",
  components: {
    UserDataTable,
    ChartLine,
    StockDataOverview,
  },
  setup() {
    let chartData=ref([
      {
        name: "close price",
        data: [

        ],
      },
    ]);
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
            //对数据进行转化，转化为表格的数据格式
            let records=res.data;
            let datas=[];
            for(let i in records){
              let point=[]
              point.push(new Date(records[i].get_time).getTime());
              point.push(+records[i].close_price);
              datas.push(point);
            }
            chartData.value[0].data=datas;
            console.log(chartData);
          })
          .catch(err=>{
            console.log((err));
          })

      } else {
        alert("请输入股票代码");
      }
    };

    return {
      chartData,
      stockNumber, // 将 stockNumber 绑定到模板中的输入框
      query, // 将 query 方法暴露给模板
    };
  },
});
</script>
