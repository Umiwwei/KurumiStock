<!--<template>-->

<!--  &lt;!&ndash;begin::Alert 股票代码&ndash;&gt;-->
<!--  <div id="alert_stock_number"  class="alert alert-primary d-flex align-items-center p-5" v-if="alert_appear">-->
<!--    &lt;!&ndash;begin::Icon&ndash;&gt;-->
<!--    <i class="ki-duotone ki-shield-tick fs-2hx text-success me-4"><span class="path1"></span><span class="path2"></span></i>-->
<!--    &lt;!&ndash;end::Icon&ndash;&gt;-->
<!--    &lt;!&ndash;begin::Wrapper&ndash;&gt;-->
<!--    <div class="d-flex flex-column">-->
<!--      &lt;!&ndash;begin::Title&ndash;&gt;-->
<!--      &lt;!&ndash;end::Title&ndash;&gt;-->

<!--      &lt;!&ndash;begin::Content&ndash;&gt;-->
<!--      <span>请输入股票代码!!!</span>-->
<!--      &lt;!&ndash;end::Content&ndash;&gt;-->
<!--    </div>-->
<!--    &lt;!&ndash;end::Wrapper&ndash;&gt;-->
<!--  </div>-->
<!--  &lt;!&ndash;end::Alert&ndash;&gt;-->
<!--  &lt;!&ndash;  begin::股票与基金的选择&ndash;&gt;-->
<!--  <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">-->
<!--    <li class="nav-item dropdown">-->
<!--      <a class="nav-link dropdown-toggle" data-bs-toggle="dropdown" href="#" role="button" aria-expanded="false">菜单</a>-->
<!--      <ul class="dropdown-menu">-->
<!--        <li><a class="nav-link dropdown-item" data-bs-toggle="tab" href="#kt_tab_pane_10">xxx</a></li>-->
<!--        <li><a class="nav-link dropdown-item" data-bs-toggle="tab" href="#kt_tab_pane_10">xx</a></li>-->
<!--        <li><a class="nav-link dropdown-item" data-bs-toggle="tab" href="#kt_tab_pane_10">xxxx</a></li>-->
<!--      </ul>-->
<!--    </li>-->
<!--    <li class="nav-item">-->
<!--      <a class="nav-link active" data-bs-toggle="tab" href="#kt_tab_pane_7">股票</a>-->
<!--    </li>-->
<!--    <li class="nav-item">-->
<!--      <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_8">基金</a>-->
<!--    </li>-->
<!--    <li class="nav-item">-->
<!--      <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_9">Link 3</a>-->
<!--    </li>-->

<!--  </ul>-->

<!--  <div class="tab-content" id="myTabContent">-->
<!--    &lt;!&ndash;      股票栏目&ndash;&gt;-->
<!--    <div class="tab-pane fade show active" id="kt_tab_pane_7" role="tabpanel">-->

<!--      <div class="row g-5 g-xl-8">-->

<!--        <div class="col-xl-2">-->
<!--          &lt;!&ndash;begin::Input group&ndash;&gt;-->
<!--          <div class="form-floating" v-if="stockHis">-->
<!--            <select class="form-select" id="TimeSelect" aria-label="Floating label select example"-->
<!--                    v-model="selectedTime">-->
<!--              <option value="0">最近一周</option>-->
<!--              <option value="1">最近一个月</option>-->
<!--              <option value="2" >最近两个月</option>-->
<!--            </select>-->
<!--            <label for="floatingSelect">选择时间段</label>-->
<!--          </div>-->
<!--          &lt;!&ndash;end::Input group&ndash;&gt;-->
<!--          <span class="card-label fw-bolder fs-3 mb-1" v-if="!stockHis">最新数据时间:xxx</span>-->
<!--        </div>-->
<!--        <div class="col-xl-6 row g-xl-8 g-5">-->
<!--          <div class="col-xl-6">-->
<!--            &lt;!&ndash;begin::Input group&ndash;&gt;-->
<!--            <div class="form-floating" >-->
<!--              <select class="form-select" id="StockSelect" aria-label="Floating label select example"-->
<!--                      v-model="stockNumber">-->
<!--                <option value="000001" selected>000001</option>-->
<!--                <option value="000002">000002</option>-->

<!--              </select>-->
<!--              <label for="floatingSelect">自选股票列表</label>-->
<!--            </div>-->
<!--            &lt;!&ndash;end::Input group&ndash;&gt;-->
<!--          </div>-->
<!--          <div class="col-xl-6">-->
<!--            &lt;!&ndash;    切换历史与实时&ndash;&gt;-->
<!--            <a-->
<!--              class="btn btn-sm btn-color-muted btn-active btn-active-primary px-4 me-1"-->
<!--              :class="{ active: stockHis === true }"-->
<!--              id="kt_charts_widget_3_year_btn"-->
<!--              @click="stockHis = true;"-->
<!--            >-->
<!--              历史数据-->
<!--            </a>-->

<!--            <a-->
<!--              class="btn btn-sm btn-color-muted btn-active btn-active-primary px-4 me-1"-->
<!--              :class="{ active:stockHis === false }"-->
<!--              id="kt_charts_widget_3_month_btn"-->
<!--              @click="stockHis = false;"-->
<!--            >-->
<!--              实时数据-->
<!--            </a>-->

<!--          </div>-->
<!--        </div>-->

<!--        &lt;!&ndash;      <div class="col-xl-2">&ndash;&gt;-->

<!--        &lt;!&ndash;      </div>&ndash;&gt;-->
<!--        &lt;!&ndash; 查询相应的股票代码信息 &ndash;&gt;-->
<!--        <div class="col-xl-2">-->
<!--          &lt;!&ndash;begin::Input group&ndash;&gt;-->
<!--          <div class="form-floating mb-7">-->
<!--            <input type="text" class="form-control" id="stock_number" placeholder="name@example.com" v-model="stockNumber"/>-->
<!--            <label for="floatingInput">股票代码</label>-->
<!--          </div>-->
<!--          &lt;!&ndash;end::Input group&ndash;&gt;-->
<!--        </div>-->
<!--        <div class="col-xl-2">-->
<!--          <a href="#" class="btn btn-light-primary hover-scale" @click="query">查询</a>-->
<!--        </div>-->
<!--      </div>-->
<!--      &lt;!&ndash;begin::Input group&ndash;&gt;-->

<!--      &lt;!&ndash;end::Input group&ndash;&gt;-->
<!--      &lt;!&ndash;begin::Row&ndash;&gt;-->
<!--      <div class="row g-5 g-xl-8">-->
<!--        <div class="col-xl-8">-->
<!--          &lt;!&ndash; linkTable begin     &ndash;&gt;-->
<!--          <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">-->
<!--            <li class="nav-item">-->
<!--              <a class="nav-link active" data-bs-toggle="tab" href="#kt_tab_pane_1">折线图</a>-->
<!--            </li>-->
<!--            <li class="nav-item">-->
<!--              <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_2">K线图</a>-->
<!--            </li>-->
<!--            <li class="nav-item">-->
<!--              <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_3">Link 3</a>-->
<!--            </li>-->
<!--          </ul>-->

<!--          <div class="tab-content" id="myTabContent">-->
<!--            <div class="tab-pane fade show active" id="kt_tab_pane_1" role="tabpanel">-->
<!--              <chart-line widget-classes="card-xl-stretch mb-xl-8"-->
<!--                          :input-series="chartLineData"-->
<!--                          :stock-number="stockNumber"-->
<!--                          :stock-name="stockName"-->
<!--                          v-if="stockHis"-->
<!--              ></chart-line>-->
<!--            </div>-->
<!--            <div class="tab-pane fade" id="kt_tab_pane_2" role="tabpanel">-->
<!--              <chart-candle-stick-->
<!--                widget-classes="card-xl-tretch mb-xl-8"-->
<!--                :input-series="chartCandleData"-->
<!--                :stock-name="stockName"-->
<!--                :stock-number="stockNumber"-->
<!--                v-if="stockHis"-->
<!--              ></chart-candle-stick>-->
<!--            </div>-->
<!--            <div class="tab-pane fade" id="kt_tab_pane_3" role="tabpanel">-->
<!--              ...-->
<!--            </div>-->
<!--          </div>-->
<!--          &lt;!&ndash;      LinkTable end&ndash;&gt;-->

<!--        </div>-->
<!--        <div class="col-xl-4">-->
<!--          &lt;!&ndash; linkTable begin     &ndash;&gt;-->
<!--          <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">-->
<!--            <li class="nav-item">-->
<!--              <a class="nav-link active" data-bs-toggle="tab" href="#kt_tab_pane_overview_1">股票概览</a>-->
<!--            </li>-->
<!--            <li class="nav-item">-->
<!--              <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_overview_2">资产</a>-->
<!--            </li>-->
<!--            <li class="nav-item">-->
<!--              <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_overview_3">Link 3</a>-->
<!--            </li>-->
<!--          </ul>-->

<!--          <div class="tab-content" id="myTabContent">-->
<!--            <div class="tab-pane fade show active" id="kt_tab_pane_overview_1" role="tabpanel">-->
<!--              <stock-data-overview-->
<!--                widget-classes="card-xl-stretch mb-xl-8"-->
<!--                widget-color="primary"-->
<!--              ></stock-data-overview>-->
<!--            </div>-->
<!--            <div class="tab-pane fade" id="kt_tab_pane_overview_2" role="tabpanel">-->

<!--              <user-data-table-->
<!--                widget-classes="card-xl-stretch mb-xl-8"-->
<!--                widget-color="primary"-->
<!--              ></user-data-table>-->
<!--            </div>-->
<!--            <div class="tab-pane fade" id="kt_tab_pane_overview_3" role="tabpanel">-->
<!--              ...-->
<!--            </div>-->
<!--          </div>-->
<!--          &lt;!&ndash;      LinkTable end&ndash;&gt;-->
<!--        </div>-->
<!--      </div>-->
<!--      &lt;!&ndash;end::Row&ndash;&gt;-->
<!--    </div>-->
<!--    <div class="tab-pane fade" id="kt_tab_pane_8" role="tabpanel">-->

<!--    </div>-->
<!--    <div class="tab-pane fade" id="kt_tab_pane_9" role="tabpanel">-->

<!--    </div>-->
<!--    <div class="tab-pane fade show active" id="kt_tab_pane_10" role="tabpanel">-->

<!--    </div>-->


<!--  </div>-->
<!--  &lt;!&ndash;  end::股票与基金的选择&ndash;&gt;-->



<!--</template>-->

<!--<script lang="ts">-->
<!--import { defineComponent, ref } from "vue";-->
<!--import ChartLine from "@/components/widgets/charts/FinancialWidget1.vue";-->
<!--import axios from "axios";-->
<!--import UserDataTable from "@/components/widgets/chaRts/FinancialWidget3.vue";-->
<!--import StockDataOverview from "@/components/widgets/charts/FinancialWidget2.vue";-->
<!--import ChartCandleStick from"@/components/widgets/charts/FinancialWidget4.vue";-->
<!--export default defineComponent({-->
<!--  name: "widgets-chart",-->
<!--  components: {-->
<!--    UserDataTable,-->
<!--    ChartLine,-->
<!--    StockDataOverview,-->
<!--    ChartCandleStick,-->
<!--  },-->
<!--  setup() {-->
<!--    let chartLineData=ref([-->
<!--      {-->
<!--        name: "close price",-->
<!--        data: [],-->
<!--      },-->
<!--    ]);-->
<!--    let chartCandleData=ref([-->
<!--      {-->
<!--        data:[]-->
<!--      },-->
<!--    ]);-->
<!--    let alert_appear=ref(false);-->
<!--    // 创建一个响应式数据来存储股票代码-->
<!--    let stockNumber = ref("");-->
<!--    let stockName=ref("");-->
<!--    let stockHis=ref(true);-->
<!--    let selectedTime=ref(2);-->
<!--    //绑定数据结束-->
<!--    // 将数据转化为折线图形式-->
<!--    let changeToLine=function(records){-->
<!--      let datas=[];-->
<!--      for(let i in records){-->
<!--        let point=[]-->
<!--        point.push(new Date(records[i].get_time).getTime());-->
<!--        point.push(+records[i].close_price);-->
<!--        datas.push(point);-->
<!--      }-->
<!--      chartLineData.value[0].data=datas;-->
<!--      console.log("line data :"+JSON.stringify(chartLineData.value));-->
<!--    }-->
<!--    let changeToCandle=function(records){-->
<!--      let datas=[];-->
<!--      for(let i in records){-->
<!--        let point={};-->
<!--        point.x=new Date(records[i].get_time).getTime();-->
<!--        let yArray=[];-->
<!--        yArray.push(records[i].open_price);-->
<!--        yArray.push(records[i].highest_price);-->
<!--        yArray.push(records[i].lowest_price);-->
<!--        yArray.push(records[i].close_price);-->
<!--        point.y=yArray;-->
<!--        datas.push(point);-->
<!--      }-->
<!--      chartCandleData.value[0].data=datas;-->
<!--      console.log("candlestick data:"+JSON.stringify(chartCandleData.value));-->
<!--    }-->
<!--    let addTime=function(data,type){-->
<!--      let time;-->
<!--      let days=60;-->
<!--      if(type=='0'){-->
<!--        days=7;-->
<!--      }-->
<!--      if(type=='1') {-->
<!--        days=30;-->
<!--      }-->
<!--      time=new Date().getTime()-->
<!--      time-=days*24*60*60*1000;-->
<!--      time =new Date(time);-->
<!--      data.beginTime=time;-->
<!--      return data;-->
<!--    }-->
<!--    let getStockHistory=function(num){-->
<!--      console.log(`查询股票代码: ${num}`);-->
<!--      let url="/stock_data/" + num;-->
<!--      let data={};-->
<!--      data=addTime(data,selectedTime.value);-->
<!--      console.log(data);-->
<!--      axios.post(url,data)-->
<!--        .then(res=>{-->
<!--          console.log("response:"+res);-->
<!--          //对数据进行转化，转化为折线图的数据格式-->
<!--          let records=res.data;-->
<!--          stockNumber.value=num;-->
<!--          changeToLine(records);-->
<!--          changeToCandle(records);-->
<!--        })-->
<!--        .catch(err=>{-->
<!--          console.log((err));-->
<!--        })-->
<!--    }-->
<!--    let getStockInfo=function(stock_number){-->
<!--      console.log("query stock_info")-->
<!--      let url="/stock_data/info/"+stock_number;-->
<!--      axios.get(url)-->
<!--        .then(res=>{-->
<!--          console.log(res);-->
<!--          let record=res.data[0];-->
<!--          console.log(record);-->
<!--          stockName.value=record.stock_name;-->
<!--        })-->
<!--        .catch(err=>{-->
<!--          console.log(err);-->
<!--        })-->
<!--    }-->
<!--    // query 函数-->
<!--    const query = () => {-->
<!--      if (stockNumber.value) {-->
<!--        alert_appear.value=false;-->
<!--        getStockHistory(stockNumber.value);-->
<!--        getStockInfo(stockNumber.value);-->
<!--      } else {-->
<!--        alert_appear.value=true;//显示alert-->
<!--        setTimeout(() => {-->
<!--          alert_appear.value = false; // 5秒后将 alert 置为 false-->
<!--        }, 4000); // 延迟4秒-->
<!--      }-->
<!--    };-->
<!--    if(chartLineData.value[0].data.length==0){-->
<!--      getStockHistory("000001");-->
<!--      getStockInfo("000001");-->
<!--    }-->
<!--    return {-->
<!--      selectedTime,-->
<!--      stockHis,-->
<!--      stockName,-->
<!--      alert_appear,-->
<!--      chartLineData,-->
<!--      chartCandleData,-->
<!--      stockNumber, // 将 stockNumber 绑定到模板中的输入框-->
<!--      query, // 将 query 方法暴露给模板-->
<!--    };-->
<!--  },-->
<!--  watch: {-->
<!--    // 监听 selectedTime 的变化-->
<!--    selectedTime() {-->
<!--      this.query();  // 执行查询操作-->
<!--    },-->
<!--    stockNumber(){-->
<!--      this.query();-->
<!--    }-->
<!--  },-->
<!--});-->
<!--</script>-->
<template>
  <!--begin::Alert 股票代码-->
  <div id="alert_stock_number" class="alert alert-primary d-flex align-items-center p-5" v-if="alert_appear">
    <i class="ki-duotone ki-shield-tick fs-2hx text-success me-4"><span class="path1"></span><span class="path2"></span></i>
    <div class="d-flex flex-column">
      <span>请输入股票代码!!!</span>
    </div>
  </div>

  <!--  begin::股票与基金的选择-->
  <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">
    <li class="nav-item dropdown">
      <a class="nav-link dropdown-toggle" data-bs-toggle="dropdown" href="#" role="button" aria-expanded="false">菜单</a>
      <ul class="dropdown-menu">
        <li><a class="nav-link dropdown-item" data-bs-toggle="tab" href="#kt_tab_pane_10">xxx</a></li>
        <li><a class="nav-link dropdown-item" data-bs-toggle="tab" href="#kt_tab_pane_10">xx</a></li>
        <li><a class="nav-link dropdown-item" data-bs-toggle="tab" href="#kt_tab_pane_10">xxxx</a></li>
      </ul>
    </li>
    <li class="nav-item">
      <a class="nav-link active" data-bs-toggle="tab" href="#kt_tab_pane_7">股票</a>
    </li>
    <li class="nav-item">
      <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_8">基金</a>
    </li>
    <li class="nav-item">
      <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_9">Link 3</a>
    </li>
  </ul>

  <div class="tab-content" id="myTabContent">
    <!-- 股票栏目-->
    <div class="tab-pane fade show active" id="kt_tab_pane_7" role="tabpanel">

      <div class="row g-5 g-xl-8">
        <div class="col-xl-2">
          <div class="form-floating" v-if="stockHis">
            <select class="form-select" id="TimeSelect" aria-label="Floating label select example"
                    v-model="selectedTime">
              <option value="0">最近一周</option>
              <option value="1">最近一个月</option>
              <option value="2">最近两个月</option>
            </select>
            <label for="floatingSelect">选择时间段</label>
          </div>
          <span class="card-label fw-bolder fs-3 mb-1" v-if="!stockHis">最新数据时间:xxx</span>
        </div>
        <div class="col-xl-6 row g-xl-8 g-5">
          <div class="col-xl-6">
            <div class="form-floating">
              <select class="form-select" id="StockSelect" aria-label="Floating label select example"
                      v-model="stockNumber">
                <option value="000001" selected>000001</option>
                <option value="000002">000002</option>
              </select>
              <label for="floatingSelect">自选股票列表</label>
            </div>
          </div>
          <div class="col-xl-6">
            <a
                class="btn btn-sm btn-color-muted btn-active btn-active-primary px-4 me-1"
                :class="{ active: stockHis === true }"
                id="kt_charts_widget_3_year_btn"
                @click="stockHis = true;"
            >
              历史数据
            </a>
            <a
                class="btn btn-sm btn-color-muted btn-active btn-active-primary px-4 me-1"
                :class="{ active:stockHis === false }"
                id="kt_charts_widget_3_month_btn"
                @click="stockHis = false;"
            >
              实时数据
            </a>
          </div>
        </div>

        <div class="col-xl-2">
          <div class="form-floating mb-7">
            <input type="text" class="form-control" id="stock_number" placeholder="name@example.com" v-model="stockNumber"/>
            <label for="floatingInput">股票代码</label>
          </div>
        </div>
        <div class="col-xl-2">
          <a href="#" class="btn btn-light-primary hover-scale" @click="query">查询</a>
        </div>
      </div>

      <!--begin::Row-->
      <div class="row g-5 g-xl-8">
        <div class="col-xl-8">
          <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">
            <li class="nav-item">
              <a class="nav-link active" data-bs-toggle="tab" href="#kt_tab_pane_1">折线图</a>
            </li>
            <li class="nav-item">
              <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_2">K线图</a>
            </li>
            <li class="nav-item">
              <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_3">Link 3</a>
            </li>
          </ul>

          <div class="tab-content" id="myTabContent">
            <div class="tab-pane fade show active" id="kt_tab_pane_1" role="tabpanel">
              <chart-line widget-classes="card-xl-stretch mb-xl-8"
                          :input-series="chartLineData"
                          :stock-number="stockNumber"
                          :stock-name="stockName"
                          v-if="stockHis"
              ></chart-line>
            </div>
            <div class="tab-pane fade" id="kt_tab_pane_2" role="tabpanel">
              <chart-candle-stick
                  widget-classes="card-xl-tretch mb-xl-8"
                  :input-series="chartCandleData"
                  :stock-name="stockName"
                  :stock-number="stockNumber"
                  v-if="stockHis"
              ></chart-candle-stick>
            </div>
            <div class="tab-pane fade" id="kt_tab_pane_3" role="tabpanel">
              ...
            </div>
          </div>
        </div>
        <div class="col-xl-4">
          <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">
            <li class="nav-item">
              <a class="nav-link active" data-bs-toggle="tab" href="#kt_tab_pane_overview_1">股票概览</a>
            </li>
            <li class="nav-item">
              <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_overview_2">资产</a>
            </li>
            <li class="nav-item">
              <a class="nav-link" data-bs-toggle="tab" href="#kt_tab_pane_overview_3">Link 3</a>
            </li>
          </ul>

          <div class="tab-content" id="myTabContent">
            <div class="tab-pane fade show active" id="kt_tab_pane_overview_1" role="tabpanel">
              <stock-data-overview
                  widget-classes="card-xl-stretch mb-xl-8"
                  widget-color="primary"
              ></stock-data-overview>
            </div>
            <div class="tab-pane fade" id="kt_tab_pane_overview_2" role="tabpanel">
              <user-data-table
                  widget-classes="card-xl-stretch mb-xl-8"
                  widget-color="primary"
              ></user-data-table>
            </div>
            <div class="tab-pane fade" id="kt_tab_pane_overview_3" role="tabpanel">
              ...
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Add Portfolio Management Table below stock and fund selections -->
    <portfolio-management-table
        widget-classes="card-xl-stretch mb-xl-8"
        widget-color="success"
        :stock-number="stockNumber"
        :stock-name="stockName"
    ></portfolio-management-table>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref } from "vue";
import ChartLine from "@/components/widgets/charts/FinancialWidget1.vue";
import axios from "axios";
import UserDataTable from "@/components/widgets/chaRts/FinancialWidget3.vue";
import StockDataOverview from "@/components/widgets/charts/FinancialWidget2.vue";
import ChartCandleStick from "@/components/widgets/charts/FinancialWidget4.vue";
import PortfolioManagementTable from "@/components/widgets/charts/UserPositonWidget.vue"; // Import Portfolio Management Table Component

export default defineComponent({
  name: "widgets-chart",
  components: {
    UserDataTable,
    ChartLine,
    StockDataOverview,
    ChartCandleStick,
    PortfolioManagementTable, // Register the Portfolio Management component
  },
  setup() {
    // Explicitly declare types for chartLineData and chartCandleData
    const chartLineData = ref<{ name: string; data: [number, number][] }[]>([
      {
        name: "close price",
        data: [],
      },
    ]);

    // Update chartCandleData type to include an array of objects with x and y
    const chartCandleData = ref<{ x: number; y: number[] }[]>([]); // Removed initial empty object

    const alert_appear = ref<boolean>(false);
    const stockNumber = ref<string>(""); // Explicitly declare type as string
    const stockName = ref<string>("");
    const stockHis = ref<boolean>(true);
    const selectedTime = ref<number>(2);

    const changeToLine = (records: any[]) => {
      let datas: [number, number][] = [];
      for (let i in records) {
        let point: [number, number] = [
          new Date(records[i].get_time).getTime(),
          +records[i].close_price,
        ];
        datas.push(point);
      }
      chartLineData.value[0].data = datas;
      console.log("line data :" + JSON.stringify(chartLineData.value));
    };

    const changeToCandle = (records: any[]) => {
      let datas: { x: number; y: number[] }[] = [];
      for (let i in records) {
        let point: { x: number; y: number[] } = {
          x: new Date(records[i].get_time).getTime(),
          y: [
            records[i].open_price,
            records[i].highest_price,
            records[i].lowest_price,
            records[i].close_price,
          ],
        };
        datas.push(point);
      }
      // Now, chartCandleData correctly expects an array of objects with x and y
      chartCandleData.value = datas;
      console.log("candlestick data:" + JSON.stringify(chartCandleData.value));
    };

    const addTime = (data: any, type: string) => {
      let time;
      let days = 60;
      if (type == "0") {
        days = 7;
      }
      if (type == "1") {
        days = 30;
      }
      time = new Date().getTime();
      time -= days * 24 * 60 * 60 * 1000;
      time = new Date(time);
      data.beginTime = time;
      return data;
    };

    const getStockHistory = (num: string) => {
      console.log(`查询股票代码: ${num}`);
      let url = "/stock_data/" + num;
      let data = {};
      data = addTime(data, selectedTime.value.toString());
      console.log(data);
      axios
          .post(url, data)
          .then((res) => {
            console.log("response:" + res);
            let records = res.data;
            stockNumber.value = num;
            changeToLine(records);
            changeToCandle(records);
          })
          .catch((err) => {
            console.log(err);
          });
    };

    const getStockInfo = (stock_number: string) => {
      console.log("query stock_info");
      let url = "/stock_data/info/" + stock_number;
      axios
          .get(url)
          .then((res) => {
            console.log(res);
            let record = res.data[0];
            console.log(record);
            stockName.value = record.stock_name;
          })
          .catch((err) => {
            console.log(err);
          });
    };

    const query = () => {
      if (stockNumber.value) {
        alert_appear.value = false;
        getStockHistory(stockNumber.value);
        getStockInfo(stockNumber.value);
      } else {
        alert_appear.value = true;
        setTimeout(() => {
          alert_appear.value = false;
        }, 4000); // 延迟4秒
      }
    };

    // Initial stock data loading
    if (chartLineData.value[0].data.length == 0) {
      getStockHistory("000001");
      getStockInfo("000001");
    }

    return {
      selectedTime,
      stockHis,
      stockName,
      alert_appear,
      chartLineData,
      chartCandleData,
      stockNumber,
      query,
    };
  },
});
</script>



