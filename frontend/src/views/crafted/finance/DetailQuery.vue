<template>


  <div class="col-xl-12">
    <div class="card shadow-sm">
      <div class="card-header collapsible cursor-pointer rotate" data-bs-toggle="collapse" data-bs-target="#kt_docs_card_collapsible">
        <h3 class="card-title fw-bold">高级搜索</h3>
        <div class="card-toolbar rotate-180">
          <i class="ki-duotone ki-down fs-1"></i>
        </div>
      </div>
      <div id="kt_docs_card_collapsible" class="collapse show">
        <div class="card-body">
          <!--    股票代码-->
          <div class="mb-10">
            <label for="exampleFormControlInput1" class="required form-label">股票代码</label>
            <input type="email" class="form-control form-control-solid" placeholder="股票代码" v-model="queryStockNumber"/>
          </div>
          <!--    股票名字-->
          <div class="mb-10">
            <label for="exampleFormControlInput1" class="required form-label">股票名字</label>
            <input type="email" class="form-control form-control-solid" placeholder="股票名字" v-model="queryStockName"/>
          </div>
          <!--    交易所-->
          <div class="mb-10">
            <label for="exampleFormControlInput1" class="required form-label">交易所</label>
            <select class="form-select form-select-solid" aria-label="Select example" v-model="queryExchangePlace">
              <option value="">不选择</option>
              <option value="sz">深圳</option>
              <option value="bj">北京</option>
              <option value="sh">上海</option>
            </select>
          </div>
          <div class="mb-10">
            <label for="exampleFormControlInput1" class="required form-label">起始时间</label>
            <input type="email" class="form-control form-control-solid" placeholder="起始时间" v-model="queryBeginTime"/>
          </div>
          <div class="mb-10">
            <label for="exampleFormControlInput1" class="required form-label">结束时间</label>
            <input type="email" class="form-control form-control-solid" placeholder="结束时间" v-model="queryEndTime"/>
          </div>
        </div>
        <div class="card-footer">
          <button

            class="btn btn-sm btn-light btn-primary"
            @click="loadStockData"
          >
            查询
          </button>
        </div>
      </div>
    </div>

    <div class="col-xl-12">
      <div class="card ">
        <div class="card-header ">
          <h3 class="card-title fw-bold">搜索结果</h3>
          <div class="card-toolbar ">
            <button
              class="btn btn-primary" @click="printTradeTable">打印</button>
          </div>
        </div>
        <div class="card-body pt-0">
          <Datatable
            :data="tableData"
            :header="tableHeader"
            :pagination="pagination"
            @page-change="loadStockData"
          >
            <template v-slot:stockName="{row:record}">
               <span
                 class="badge"
               >
                 {{record.stockName }}
               </span>
            </template>
            <template v-slot:exchangePlace="{row:record}">
               <span
                 class="badge"
               >
                 {{record.exchangePlace }}
               </span>
            </template>
            <template v-slot:getTime="{row:record}">
               <span
                 class="badge"
               >
                 {{record.getTime }}
               </span>
            </template>
            <template v-slot:openPrice="{row:record}">
               <span
                 class="badge"
               >
                 {{record.openPrice }}
               </span>
            </template>
            <template v-slot:closePrice="{row:record}">
               <span
                 class="badge"
               >
                 {{record.closePrice }}
               </span>
            </template>
            <template v-slot:stockNumber="{row:record}">
               <span
                 class="badge"
               >
                 {{record.stockNumber }}
               </span>
            </template>
            <template v-slot:actions="{ row: record }">
              <button
                class="btn btn-sm btn-light btn-primary"
                @click="$router.push({ path: '/crafted/finance/table?', query: { stock_number: record.stockNumber } });"
              >
                查看详情
              </button>
            </template>
          </Datatable>
        </div>
      </div>

    </div>
  </div>





</template>

<script lang="ts">
import ApiService from "@/core/services/ApiService";

interface StockData {
  stockNumber: string
  stockName: string
  exchangePlace:string
  getTime: string
  openPrice?: number
  closePrice?: number
  realPrice?:number
}

import { defineComponent, onMounted, ref } from "vue";
import Datatable from "@/components/kt-datatable/KTDataTable.vue";
import { types } from "sass";
import { ElLoading, ElMessage } from "element-plus";
import { useRouter } from "vue-router";

export default defineComponent({
  name: "widgets-chart",
  components: {
    Datatable
  },
  setup() {
    const tableHeader = ref([
      {columnName: "股票名字", columnLabel: "stockName", sortEnabled: true},
      {columnName: "股票代码", columnLabel: "stockNumber", sortEnabled: true},
      {columnName: "交易所", columnLabel: "exchangePlace", sortEnabled: true},
      {columnName: "时间", columnLabel: "getTime", sortEnabled: true},
      {columnName: "开盘价格", columnLabel: "openPrice", sortEnabled: false},
      {columnName: "闭盘价格", columnLabel: "closePrice", sortEnabled: false},
      {columnName: "操作", columnLabel: "actions", sortEnabled: false}
    ]);
    const pagination = ref({
      page: 1,
      pageSize: 10,
      total: 0
    })
    const tableData = ref<StockData[]>([]);
    const queryStockNumber=ref("000001");
    const queryStockName=ref("平安");
    const queryExchangePlace=ref("sz");
    const queryBeginTime=ref("2024-01-01");
    const queryEndTime=ref("2025-01-10");
    /*************************/
    const loadStockData = async (page = 1) => {
      console.log("load");
      tableData.value=[];
      console.log(page);
      console.log(typeof page);
      if(typeof page==='object'){
        page=1;
      }
      console.log(page)
      const loading = ElLoading.service({
        lock: true,
        text: '正在获取数据...',
        background: 'rgba(0, 0, 0, 0.7)'
      })
      try {
        const params = {
          page:page,
          size: pagination.value.pageSize,
          stockNumber: queryStockNumber.value,
          exchangePlace:queryExchangePlace.value,
          beginTime:queryBeginTime.value,
          endTime:queryEndTime.value,
          stockName:queryStockName.value,

        }
        console.log(params);
        const response = await ApiService.query('/stock_data/history/detail_query', { params })
        // 注意这里的数据获取
        tableData.value = response.data.records  // 使用 records 获取数据列表
        pagination.value.total = response.data.total  // 总记录数
        pagination.value.page = page;
        // 关闭加载提示
        loading.close()

        // 显示成功消息
        ElMessage.success({
          message: "获取成功",
          type: '成功'
        })
      } catch (error) {
        console.error('获取记录失败', error)
        ElMessage.error({
          message: '抓取失败：',
          type: 'error'
        })
      }
    }
// 打印交易记录
    const printTradeTable = () => {
      const printWindow = window.open('', '', 'height=600,width=800');

      // 构建交易记录数据的表格内容
      let tableContent = `
        <h2>股票搜索列表</h2>
        <table border="1" style="width: 100%; border-collapse: collapse; text-align: left;">
          <thead>
            <tr>
              <th>股票代号</th>
              <th>股票名字</th>
              <th>交易所</th>
              <th>获取时间</th>
              <th>开盘价</th>
              <th>闭盘价</th>
            </tr>
          </thead>
          <tbody>
      `;

        tableData.value.forEach((trade) => {
        tableContent += `
          <tr>
            <td>${trade.stockNumber}</td>
            <td>${trade.stockName}</td>
            <td>${trade.exchangePlace}</td>
            <td>${trade.getTime}</td>
            <td>${trade.openPrice}</td>
            <td>${trade.closePrice}</td>
          </tr>
        `;
      });

      tableContent += `</tbody></table>`;

      // 打开打印窗口并写入 HTML 内容
      if (printWindow) {
        printWindow.document.write('<html><head><title>交易记录</title></head><body>');
        printWindow.document.write(tableContent);  // 表格内容
        printWindow.document.write('</body></html>');
        printWindow.document.close();
        printWindow.print(); // 打印
      }
    };
    const goToDetail =(stockNumber)=> {
      const router=useRouter();
      router.push({ path: '/crafted/finance/table', query: { stock_number: stockNumber } });
    }
    return {
      tableHeader,//表头
      tableData,//表数据
      pagination,//页数管理
      queryStockNumber,//搜索
      queryBeginTime,//搜索
      queryEndTime,//搜索
      queryStockName,//搜索
      queryExchangePlace,//搜索
      loadStockData,//加载搜索数据
      printTradeTable,//打印
      goToDetail,//详情
    };
  },

});
</script>
