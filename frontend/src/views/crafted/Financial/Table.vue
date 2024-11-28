<template>
  <!--begin::Alert 股票代码-->
  <div id="alert_stock_number"  class="alert alert-primary d-flex align-items-center p-5" v-if="alert_appear">
    <!--begin::Icon-->
    <i class="ki-duotone ki-shield-tick fs-2hx text-success me-4"><span class="path1"></span><span class="path2"></span></i>
    <!--end::Icon-->

    <!--begin::Wrapper-->
    <div class="d-flex flex-column">
      <!--begin::Title-->
      <h4 class="mb-1 text-dark">提示</h4>
      <!--end::Title-->

      <!--begin::Content-->
      <span>请输入股票代码!!!</span>
      <!--end::Content-->
    </div>
    <!--end::Wrapper-->
  </div>
  <!--end::Alert-->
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
      :input-series="chartLineData"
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
    <div class="col-xl-8">
      <chart-candle-stick
        widget-classes="card-xl-tretch mb-xl-8"
        :input-series="chartCandleData"
        ></chart-candle-stick>
    </div>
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
import StockDataOverview from "@/components/widgets/charts/FinancialWidget2.vue";
import ChartCandleStick from"@/components/widgets/charts/FinancialWidget4.vue";
export default defineComponent({
  name: "widgets-chart",
  components: {
    UserDataTable,
    ChartLine,
    StockDataOverview,
    ChartCandleStick,
  },
  setup() {
    let chartLineData=ref([
      {
        name: "close price",
        data: [],
      },
    ]);
    let chartCandleData=ref([
      {
        data:[]
      },
    ]);
    let alert_appear=ref(false);
    // 创建一个响应式数据来存储股票代码
    const stockNumber = ref("");
    // 将数据转化为折线图形式
    let changeToLine=function(records){
      let datas=[];
      for(let i in records){
        let point=[]
        point.push(new Date(records[i].get_time).getTime());
        point.push(+records[i].close_price);
        datas.push(point);
      }
      chartLineData.value[0].data=datas;
      console.log("line data :"+JSON.stringify(chartLineData.value));
    }
    let changeToCandle=function(records){
      let datas=[];
      for(let i in records){
        let point={};
        point.x=new Date(records[i].get_time).getTime();
        let yArray=[];
        yArray.push(records[i].open_price);
        yArray.push(records[i].highest_price);
        yArray.push(records[i].lowest_price);
        yArray.push(records[i].close_price);
        point.y=yArray;
        datas.push(point);
      }
      chartCandleData.value[0].data=datas;
      console.log("candlestick data:"+JSON.stringify(chartCandleData.value));
    }
    let getStockHistory=function(num){
      console.log(`查询股票代码: ${num}`);
      let url="/stock_data/" + num;
      axios.get(url)
        .then(res=>{
          console.log("response:"+res);
          //对数据进行转化，转化为折线图的数据格式
          let records=res.data;
          changeToLine(records);
          changeToCandle(records);
        })
        .catch(err=>{
          console.log((err));
        })
    }
    // query 函数
    const query = () => {
      if (stockNumber.value) {
        alert_appear.value=false;
        getStockHistory(stockNumber.value)
      } else {
        alert_appear.value=true;//显示alert
        setTimeout(() => {
          alert_appear.value = false; // 5秒后将 alert 置为 false
        }, 4000); // 延迟4秒
      }
    };
    if(chartLineData.value[0].data.length==0){
      getStockHistory("000001");
    }
    return {
      alert_appear,
      chartLineData,
      chartCandleData,
      stockNumber, // 将 stockNumber 绑定到模板中的输入框
      query, // 将 query 方法暴露给模板
    };
  },
});
</script>
