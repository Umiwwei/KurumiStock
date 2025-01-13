<template>

  <!--begin::Alert 股票代码不能为空-->
  <div id="alert_stock_number"  class="alert alert-primary d-flex align-items-center p-5" v-if="alert_appear">
    <!--begin::Icon-->
    <i class="ki-duotone ki-shield-tick fs-2hx text-success me-4"><span class="path1"></span><span class="path2"></span></i>
    <!--end::Icon-->
    <!--begin::Wrapper-->
    <div class="d-flex flex-column">
      <!--begin::Title-->
      <!--end::Title-->

      <!--begin::Content-->
      <span>请输入有效的股票代码!!!</span>
      <!--end::Content-->
    </div>
    <!--end::Wrapper-->
  </div>
  <!--end::Alert-->

  <!--  begin::股票与基金的选择-->
  <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">
    <li class="nav-item dropdown">
      <a class="nav-link dropdown-toggle" data-bs-toggle="dropdown" href="#" role="button" aria-expanded="false">菜单</a>
      <ul class="dropdown-menu">
<!--        行情的大致图的跳转-->
        <li><a class="nav-link dropdown-item" data-bs-toggle="tab" href="#stockPanel">行情预览</a></li>
<!--        购买的跳转-->
        <li><a class="nav-link dropdown-item"  href="/crafted/Financial/TradeRecordManagement">交易</a></li>
      </ul>
    </li>
    <li class="nav-item">
      <a class="nav-link active" data-bs-toggle="tab" href="#stockPanel">股票</a>
    </li>
<!--    <li class="nav-item">-->
<!--      <a class="nav-link" data-bs-toggle="tab" href="#fundPanel">通用货币</a>-->
<!--    </li>-->


  </ul>

  <div class="tab-content tab-pane fade show active" id="dataChart" role="tabpanel">

    <!--      股票栏目-->
    <div class="tab-pane fade show active" id="stockPanel" role="tabpanel">

      <div class="row g-5 g-xl-8">

        <div class="col-xl-2">
          <!--begin::Input group-->
          <div class="form-floating" v-if="stockHis">
            <select class="form-select" id="TimeSelect" aria-label="Floating label select example"
                    v-model="selectedTime">
              <option value="0">最近一周</option>
              <option value="1">最近一个月</option>
              <option value="2" >最近两个月</option>
            </select>
            <label for="floatingSelect">选择时间段</label>
          </div>
          <!--end::Input group-->
          <span class="card-label fw-bolder fs-7 mb-1" v-if="!stockHis">最新获取数据时间:{{getRealTime}}</span>
          <span class="card-label fw-bolder fs-3 mb-1 d-block"
                :class="openToSell ? 'text-success' : 'text-danger'"
                v-if="!stockHis"> {{ openToSell ? "开盘中" : "闭盘中" }}</span>
          <span class="card-label fw-bolder fs-3 mb-1 text-muted" v-if="!stockHis">显示{{recentData? '最近工作日':'今天'}}的数据</span>
        </div>
        <div class="col-xl-6 row g-xl-8 g-5">
          <div class="col-xl-6">
            <!--begin::Input group-->
            <div class="form-floating" >
              <select class="form-select" id="StockSelect" aria-label="Floating label select example"
                      v-model="pickedStockNumber">
                <option value="0" selected>未选择</option>
                <option value="000001" >000001</option>
                <option value="000002">000002</option>

              </select>
              <label for="floatingSelect">自选股票列表</label>
            </div>
            <!--end::Input group-->
          </div>

          <div class="col-xl-6">
            <!--    切换历史与实时-->
            <a
              class="btn btn-sm btn-color-muted btn-active btn-active-primary px-4 me-1"
              :class="{ active: stockHis === true }"
              id="historyButton"
              @click="stockHis = true;stopInterval();"
            >
              历史数据
            </a>
            <a
              class="btn btn-sm btn-color-muted btn-active btn-active-primary px-4 me-1"
              :class="{ active:!stockHis  }"
              id="realTimeButton"
              @click="stockHis = false;startInterval()"
            >
              实时数据
            </a>
            <a
              class="btn btn-sm btn-color-muted btn-active btn-active-primary px-4 me-1 active"
              id="predictButton"
              @click="$router.push('/crafted/Financial/chat')"
            >
              试试AI预测吧
            </a>
          </div>
        </div>

        <!-- 查询相应的股票代码信息 -->
        <div class="col-xl-2">

          <!--begin::Input group-->
          <div class="form-floating mb-7">
            <input type="text" class="form-control" id="stock_number" placeholder="name@example.com" v-model="stockNumber"/>
            <label for="floatingInput">股票代码</label>
          </div>
          <!--end::Input group-->

        </div>
        <div class="col-xl-2">
          <a href="#" class="btn btn-light-primary hover-scale" style="margin-right: 5px;" @click="query">查询</a>
          <a href="#" class="btn btn-light-primary hover-scale" @click="$router.push('/finance/detailQuery')" v-if="stockHis">高级查询</a>
          <a href="#" class="btn btn-light-primary hover-scale" @click="showPredictModal" v-if="!stockHis">猜涨跌</a>
        </div>
      </div>
      <!--begin::Input group-->

      <!--end::Input group-->
      <!--begin::Row-->
      <div class="row g-5 g-xl-8">
        <div class="col-xl-8">
          <!-- linkTable begin     -->
          <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">
            <li class="nav-item">
              <a class="nav-link active" data-bs-toggle="tab" href="#lineChartPanel">折线图</a>
            </li>
            <li class="nav-item" v-if="stockHis">
              <a class="nav-link" data-bs-toggle="tab" href="#candleChartPanel">K线图</a>
            </li>
          </ul>

          <div class="tab-content" id="myTabContent">
            <div class="tab-pane fade show active" id="lineChartPanel" role="tabpanel">
              <chart-line widget-classes="card-xl-stretch mb-xl-8"
                          :input-data="LineChartDataHis"
                          v-if="stockHis"
              ></chart-line>
              <chart-line widget-classes="card-xl-stretch mb-xl-8"
                          :input-data="LineChartDataReal"
                          v-if="!stockHis"
              ></chart-line>
            </div>
            <div class="tab-pane fade" id="candleChartPanel" role="tabpanel">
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
          <!--      LinkTable end-->

        </div>
        <div class="col-xl-4">
          <!-- linkTable begin     -->
          <ul class="nav nav-tabs nav-line-tabs mb-5 fs-6">
            <li class="nav-item">
              <a class="nav-link active" data-bs-toggle="tab" href="#stockPreview">股票概览</a>
            </li>
            <li class="nav-item">
              <a class="nav-link" data-bs-toggle="tab" href="#userPreview">资产</a>
            </li>

          </ul>

          <div class="tab-content" id="myTabContent">
            <div class="tab-pane fade show active" id="stockPreview" role="tabpanel">
              <stock-data-overview
                widget-classes="card-xl-stretch mb-xl-8"
                widget-color="primary"
                :input-data=stockPreviewPanel
              ></stock-data-overview>
            </div>
            <div class="tab-pane fade" id="userPreview" role="tabpanel">

              <user-data-table
                widget-classes="card-xl-stretch mb-xl-8"
                widget-color="primary"
              ></user-data-table>
            </div>
            <div class="tab-pane fade" id="kt_tab_pane_overview_3" role="tabpanel">
              ...
            </div>
          </div>
          <!--      LinkTable end-->
        </div>
      </div>
      <!--end::Row-->
    </div>
    <div class="tab-pane fade" id="fundPanel" role="tabpanel">
      <div class="col-xl-4">
        <div class="card">

          <div class="card-header border-0 pt-6 w-100">
            <h3 class="card-title fw-bold">原油价格</h3>
            <div class="d-flex justify-content-lg-start w-100">
              <button type="button"
                      class="btn btn-primary me-3"
                      @click="">
                刷新
              </button>
              <span class="fw-bold fs-6">
              刷新时间:
            </span>
            </div>
          </div>
          <div class="card-body ">
            实时价格:
          </div>
        </div>



      </div>
      </div>

    </div>
    <div class="tab-pane fade" id="futuresPanel" role="tabpanel">

    </div>
    <div class="tab-pane fade show active" id="kt_tab_pane_10" role="tabpanel">

    </div>



  <!--  end::股票与基金的选择-->
<predict-modal
  ref="predictModal"
  @predict="submitPredict"
>

</predict-modal>


</template>

<script lang="ts">
import { defineComponent, ref } from "vue";
import ChartLine from "@/components/widgets/charts/FinancialWidget1.vue";
import axios from "axios";
import UserDataTable from "@/components/widgets/charts/FinancialWidget3.vue";
import StockDataOverview from "@/components/widgets/charts/FinancialWidget2.vue";
import ChartCandleStick from "@/components/widgets/charts/FinancialWidget4.vue";
import JwtService from "@/core/services/JwtService";
import KTIcon from "@/core/helpers/kt-icon/KTIcon.vue";
import { useRoute } from "vue-router";
import PredictModal from "@/views/crafted/finance/predict.vue";
import apiService from "@/core/services/ApiService";
import { ElMessage } from "element-plus";

export default defineComponent({
  name: "widgets-chart",
  components: {
    PredictModal,
    KTIcon,
    UserDataTable,
    ChartLine,
    StockDataOverview,
    ChartCandleStick,
  },
  setup() {
    /***********************************定义绑定的变量**************************/
    //股票概览的数据面板的数据绑定
    const stockPreviewPanel=ref({
        stockNumber: "222",
        stockName: "1111",
        closePrice: '12.34',
        turnoverRate: 5.6,
        turnover: 1000000,
        amplitude: 2.1,
        getTime: '2024-12-14 12:00:00'
      });
    //历史数据的数据面板的数据绑定
    const LineChartDataHis=ref({
    inputSeries: [
      { name: 'Series 1', data: [100, 200] },
    ],
      stockNumber: '000001',
      stockName: 'Example Stock Name'
    })
    //实时数据的数据面板的额数据绑定
    const LineChartDataReal=ref({
      inputSeries: [
        { name: 'Series 1', data: [100, 200] },
      ],
      stockNumber: '000001',
      stockName: 'Example Stock Name'
    })
    //对自选股票的列表的保存
    const pickedList=ref(null);

    let chartCandleData=ref([
      {
        data:[]
      },
    ]);
    const getRealTime=ref(null);
    const IsOpen=ref(null);
    const alert_appear=ref(false);
    // 创建一个响应式数据来存储股票代码
    const stockNumber = ref("");
    const stockName=ref("");
    const stockHis=ref(true);
    const selectedTime=ref(2);
    const pickedStockNumber=ref("0");
    const openToSell=ref(null);
    const recentData=ref(null);
    const predictModal=ref<InstanceType<typeof PredictModal>|null>(null);
    //绑定数据结束
    //初始化数据
    let intervalID=null;
    //初始化数据结束
    let formattedDate=function(date){
      const year = date.getFullYear();
      const month = String(date.getMonth() + 1).padStart(2, '0'); // 补0
      const day = String(date.getDate()).padStart(2, '0');
      const hours = String(date.getHours()).padStart(2, '0');
      const minutes = String(date.getMinutes()).padStart(2, '0');
      const seconds = String(date.getSeconds()).padStart(2, '0');
      return `${year}-${month}-${day} ${hours}:${minutes}:${seconds}`;
    }
    // 将数据转化为折线图形式
    let changeToLine=function(records){
      let datas=[];
      for(let i in records){
        let point=[]
        point.push(new Date(records[i].getTime).getTime());
        point.push(+records[i].closePrice);
        datas.push(point);
      }
      //更新数据
      LineChartDataHis.value.stockName=stockName;
      LineChartDataHis.value.stockNumber=stockNumber
      LineChartDataHis.value.inputSeries[0].data=datas;

    }
    let changeToCandle=function(records){
      let datas=[];
      for(let i in records){
        let point={};
        point.x=new Date(records[i].getTime).getTime();
        let yArray=[];
        yArray.push(records[i].openPrice);
        yArray.push(records[i].highestPrice);
        yArray.push(records[i].lowestPrice);
        yArray.push(records[i].closePrice);
        point.y=yArray;
        datas.push(point);
      }
      chartCandleData.value[0].data=datas;
      console.log("candlestick data:"+JSON.stringify(chartCandleData.value));
    }
    //更新股票概览的数据
    const reloadStockPreviewPanel=function(record){
      stockPreviewPanel.value.stockName=stockName;
      stockPreviewPanel.value.stockNumber=record.stockNumber;
      stockPreviewPanel.value.closePrice=record.closePrice;
      stockPreviewPanel.value.turnover=record.turnover;
      stockPreviewPanel.value.turnoverRate=record.turnoverRate;
      stockPreviewPanel.value.amplitude=record.amplitude;
      stockPreviewPanel.value.getTime=record.getTime;
    }
    //判断是否在开盘时间内
    let isWithinTradingHours=function() {
      const now = new Date();
      const currentHours = now.getHours();
      const currentMinutes = now.getMinutes();

      // 判断是否在上午时间段（9:30 - 11:30）
      const isMorning = currentHours === 9 && currentMinutes >= 30 || (currentHours > 9 && currentHours < 11) || (currentHours === 11 && currentMinutes <= 30);

      // 判断是否在下午时间段（13:00 - 15:00）
      const isAfternoon = (currentHours === 13 || currentHours === 14) || (currentHours === 15 && currentMinutes === 0);

      // 如果在时间段内，返回 true
      return isMorning || isAfternoon;
    }
    let addTime=function(data,type){
      let time;
      let days=60;
      if(type=='0'){
        days=7;
      }
      if(type=='1') {
        days=30;
      }
      // days=2564;
      time=new Date().getTime()
      time-=days*24*60*60*1000;
      time =new Date(time);
      data.beginTime=time;
      return data;
    }
    let getStockHistory=function(num){
      console.log(`查询股票代码: ${num}`);
      let url="/stock_data/" + num;
      let data={};
      data=addTime(data,selectedTime.value);
      console.log(data);
      axios.post(url,data)
        .then(res=>{
          if(res.data.length==0){
            alert_appear.value=true;//显示alert
            setTimeout(() => {
              alert_appear.value = false; // 5秒后将 alert 置为 false
            }, 4000); // 延迟4秒
            return;
          }
          console.log("history data response:"+JSON.stringify(res.data));
          reloadStockPreviewPanel(res.data[0]);//传入最新的数据,排过序所以是第一个
          //对数据进行转化，转化为折线图的数据格式
          let records=res.data;
          stockNumber.value=num;
          changeToLine(records);
          changeToCandle(records);
        })
        .catch(err=>{
          console.log((err));
        })
    }
    /*将实时的数据转化为折线图的数据*/
    let changeRealTimeDataLine=function(records){
      let datas=[];
      for(let i in records){
        let point=[]
        console.log(new Date(records[i].getTime));
        point.push(new Date(records[i].getTime).getTime());
        point.push(+records[i].newPrice);
        datas.push(point);
      }
      LineChartDataReal.value.stockNumber=stockNumber;
      LineChartDataReal.value.stockName=stockName;
      LineChartDataReal.value.inputSeries[0].data=datas;
    }
    //获取最近工作日的数据
    let getRecentRealStockData=function(stock_Number){
      let url="/stock_data/real/recent/"+stock_Number;
      console.log("query recent stock_realtime");
      axios.get(url)
        .then(res=>{
          console.log("realtime recent data:"+JSON.stringify(res.data));
          changeRealTimeDataLine(res.data);


        })
        .catch(err=>{
          console.log(err);
        });
    }
    let getRealStockData=function(stock_Number){
      console.log("query stock_realtime");
      let url="/stock_data/real/"+stock_Number;
      axios.get(url)
        .then(res=>{
          console.log("realtime data:"+JSON.stringify(res.data));

          openToSell.value=isWithinTradingHours();//判断是否在工作时间内
          openToSell.value = res.data.length != 0;//为空则代表当天没数据
          getRealTime.value=formattedDate(new Date());
          if(res.data.length==0){
            recentData.value=true;
            getRecentRealStockData(stock_Number);
          }
          else{
            recentData.value=false;
            changeRealTimeDataLine(res.data);
          }
        })
        .catch(err=>{
          console.log(err);
        });
    }
    let getStockInfo=function(stock_Number){
      console.log("query stock_info")
      let url="/stock_data/info/"+stock_Number;
      axios.get(url)
        .then(res=>{
          console.log(res);
          let record=res.data[0];
          console.log(record);
          stockName.value=record.stockName;
        })
        .catch(err=>{
          console.log(err);
        })
    }
    // query 函数
    const query = () => {
      console.log("get token:"+JwtService.getToken());
      if (stockNumber.value) {
        if(stockNumber.value!=pickedStockNumber.value){
          pickedStockNumber.value="0";
        }
        alert_appear.value=false;
        getRealStockData(stockNumber.value);
        getStockHistory(stockNumber.value);
        getStockInfo(stockNumber.value);
      } else {
        alert_appear.value=true;//显示alert
        setTimeout(() => {
          alert_appear.value = false; // 5秒后将 alert 置为 false
        }, 4000); // 延迟4秒
      }
    };
    /*设定每隔一段时间进行查询*/
    let startInterval=function() {
      // 如果已经有定时器在运行，则避免重复创建
      if (intervalID) return;
      intervalID = setInterval(() => {
        getRealStockData(stockNumber.value); // 调用函数
      }, 60000); // 每隔1分钟执行
    };
    /*暂停重复的查询*/
    let stopInterval=function() {
      if (intervalID) {
        clearInterval(intervalID); // 清除定时器
        intervalID = null; // 重置定时器 ID
      }
    };
    const showPredictModal = async (item) => {
      const obj = await getPredict(); // 等待异步操作完成
      console.log("obj", JSON.stringify(obj)); // obj 包含结果
      predictModal.value?.show(obj);
    };

    const getPredict = async () => {
      let obj = {};
      let url = "/users/get_predict";
      try {
        let params = {
          time: new Date().toISOString(),
          stockNumber: stockNumber.value,
          userId: JwtService.getToken(),
        };
        const response = await apiService.query(url, { params });

        console.log(response);
        const yesData = await apiService.query("stock_data/" + stockNumber.value);
        let oldPrice = yesData.data[yesData.data.length - 1].closePrice;
        console.log("predict", oldPrice);

        const nowData = await apiService.query(
          "stock_data/real/" + stockNumber.value
        );
        let nowPrice = nowData.data[nowData.data.length - 1].newPrice;
        console.log(nowPrice);

        let trueDirection = nowPrice >= oldPrice ? "up" : "down";
        obj.yestDirection = response.data.direction === "up" ? "涨" : (response.data.direction === "down" ? "跌" : "");
        obj.yestOk = trueDirection === response.data.direction ? "对" : "错";
      } catch (e) {
        console.log("error", e);
      }
      return obj; // 返回结果对象
    };
    const submitPredict=(sourceData)=>{
      console.log(sourceData);
      let url="/users/set_predict";
      let data={}
      data.userId=JwtService.getToken();
      data.stockNumber=stockNumber.value;
      data.time=new Date().toISOString();
      data.direction=sourceData.direction;
      apiService.post(url,data)
        .then(res=>{
          console.log(res);
          ElMessage.success("提交成功");
        })
        .catch(err=>{
          console.log(err);
        })
    }
    //设定初始的数据
    const route = useRoute();
    const urlStockNumber = route.query.stock_number;
    if (urlStockNumber) {
      stockNumber.value = urlStockNumber;
    } else {
      stockNumber.value = "000001"; // 默认值
    }
      getStockHistory(stockNumber.value);
      getStockInfo(stockNumber.value);
      getRealStockData(stockNumber.value);
    return {
      getRealTime,
      IsOpen,
      selectedTime,
      stockHis,
      stockName,
      alert_appear,
      chartCandleData,
      openToSell,
      predictModal,//modal
      recentData,//是否是最近的实时数据
      pickedStockNumber,//选择的股票代码
      stockPreviewPanel,//股票的概览的面板输入数据
      LineChartDataHis,//历史数据面板上的折线图的数据
      LineChartDataReal,//实时数据面板上的折线图的数据
      stockNumber, // 将 stockNumber 绑定到模板中的输入框
      query, // 将 query 方法暴露给模板
      startInterval,
      stopInterval,
      showPredictModal,
      submitPredict,
    };
  },
  watch: {
    // 监听 selectedTime 的变化
    selectedTime() {

      this.query();  // 执行查询操作
    },
    pickedStockNumber(){
      if (this.pickedStockNumber === "0") {
        return; // 如果选择的是 "0"，直接退出
      }

      // 只有在 pickedStockNumber 和 stockNumber 不同时才更新并查询
      if (this.stockNumber !== this.pickedStockNumber) {
        this.stockNumber = this.pickedStockNumber;
        this.query(); // 触发查询逻辑
      }
    }
  },
});
</script>
