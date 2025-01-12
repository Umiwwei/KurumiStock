<template>
  <div class="card card-flush pt-3 mb-5 mb-lg-10">
    <!--begin::Card header-->
    <div class="card-header">
      <!--begin::Card title-->
      <div class="card-title">
        <h2 class="fw-bold">天气搜索</h2>
        <label style="margin-left: 10rem;font-size: 1.5vmin">
        当前天气：<br>
          {{todayWeather.weatherType}}
      </label>
        <label style="margin-left: 10rem;font-size: 1.5vmin">
          aqi：<br>
          {{todayWeather.aqi}}
        </label>
        <label style="margin-left: 10rem;font-size: 1.5vmin">
          日出：<br>
          {{todayWeather.sunrise}}
        </label>
        <label style="margin-left: 10rem;font-size: 1.5vmin">
          日落：<br>
          {{todayWeather.sunset}}
        </label>
        <label style="margin-left: 10rem;font-size: 1.5vmin">
          小贴士：<br>
          {{todayWeather.notice}}
        </label>
      </div>

      <!--begin::Card title-->
    </div>
    <!--end::Card header-->
    <div class="card-body pt-0" style="margin-top:3.5em">
      <!--begin::Custom fields-->
      <div class="d-flex flex-column mb-15 fv-row">
        <!--begin::Table wrapper-->
        <div class="table-responsive">
          <!--begin::Table-->
          <table
            id="kt_create_new_custom_fields"
            class="table align-middle table-row-dashed fw-semibold fs-6 gy-5"
          >
            <!--begin::Table head-->
            <thead>
            <tr
              class="text-start text-muted fw-bold fs-7 text-uppercase gs-0"
            >
              <th class="pt-0">定时城市</th>
              <th class="pt-0">时间间隔</th>
              <th class="pt-0">操作</th>
              <th class="pt-0">状态</th>
            </tr>
            </thead>
            <!--end::Table head-->

            <!--begin::Table body-->
            <tbody>
            <tr>
              <td>
                <input
                  type="text"
                  class="form-control form-control-solid"
                  name="city-name"
                  value=""
                  v-model="cityFortime"
                  style="width: 50%"
                  placeholder="请输入城市名称"
                />
              </td>
              <td>
                <input
                  type="text"
                  class="form-control form-control-solid"
                  name="city-name"
                  value=""
                  v-model="time"
                  style="width: 50%"
                  placeholder="请输入间隔时间（秒）"
                />
              </td>
              <td>
                <button
                  type="button"
                  class="btn btn-light-primary me-auto"
                  id="kt_create_new_custom_fields_add"
                  @click="getTimer"
                >
                  定时
                </button>
              </td>
              <td>
                <label>
                  状态:{{Status}}
                </label>
              </td>
            </tr>
            </tbody>
            <!--end::Table body-->
          </table>
          <!--end:Table-->
        </div>
        <!--end::Table wrapper-->

        <!--begin::Add custom field-->
        <!--end::Add custom field-->
      </div>
      <!--end::Custom fields-->

    </div>    <!--begin::Card body-->
    <div class="card-body pt-0">
      <!--begin::Custom fields-->
      <div class="d-flex flex-column mb-15 fv-row">
        <!--begin::Table wrapper-->
        <div class="table-responsive">
          <!--begin::Table-->
          <table
            id="kt_create_new_custom_fields"
            class="table align-middle table-row-dashed fw-semibold fs-6 gy-5"
          >
            <!--begin::Table head-->
            <thead>
            <tr
              class="text-start text-muted fw-bold fs-7 text-uppercase gs-0"
            >
              <th class="pt-0">城市</th>
              <th class="pt-0">日期</th>
              <th class="pt-0">搜索</th>
              <th class="pt-0">下载</th>
              <th class="pt-0 text-end">删除</th>
            </tr>
            </thead>
            <!--end::Table head-->

            <!--begin::Table body-->
            <tbody>
            <tr>
              <td>
                <input
                  type="text"
                  class="form-control form-control-solid"
                  name="city-name"
                  value=""
                  v-model="city" :readonly="Status === '正在定时'"
                  placeholder="请输入城市名称"
                />
              </td>
              <td>
                <input
                  type="text"
                  class="form-control form-control-solid"
                  name="date"
                  value=""
                  v-model="date" :readonly="Status === '正在定时'"
                  placeholder="请输入日期"
                />
              </td>
              <td>
                <button
                  type="button"
                  class="btn btn-light-primary me-auto"
                  id="kt_create_new_custom_fields_add"
                  @click="fetchWeatherData"
                >
                  搜索
                </button>
              </td>
              <td>
                <button
                  STYLE="margin-right: 20vmin"
                  type="button"
                  class="btn btn-light-primary me-auto"
                  id="kt_create_new_custom_fields_add"
                  @click="downloadData"
                >
                  下载
                </button>
              </td>
              <td class="text-end">
                <button
                type="button"
                class="btn btn-icon btn-flex btn-active-light-primary w-30px h-30px me-3"
                data-kt-action="field_remove"
                @click="clearData"
              >
                <KTIcon icon-name="trash" icon-class="fs-3" />
              </button>
              </td>
            </tr>
            </tbody>
            <!--end::Table body-->
          </table>
          <!--end:Table-->
        </div>
        <!--end::Table wrapper-->

        <!--begin::Add custom field-->

        <!--end::Add custom field-->
      </div>
      <!--end::Custom fields-->

    </div>
    <!--end::Card body-->
  </div>

  <!--begin::Tables Widget 13-->
  <div :class="widgetClasses" class="card">
    <!--begin::Header-->
    <div class="card-header border-0 pt-5">
      <h3 class="card-title align-items-start flex-column">
        <span class="card-label fw-bold fs-3 mb-1">天气</span>
      </h3>
      <div v-if="isLoading" class="loader-wrapper">
        <span class="loader"></span>
        <span class="loading-text">Loading...</span>
      </div>
      <div class="card-toolbar">
        <!--begin::Menu-->
        <button
          type="button"
          class="btn btn-sm btn-icon btn-color-primary btn-active-light-primary"
          data-kt-menu-trigger="click"
          data-kt-menu-placement="bottom-end"
          data-kt-menu-flip="top-end"
        >
          <KTIcon icon-name="category" icon-class="fs-2" />
        </button>
        <Dropdown2></Dropdown2>
        <!--end::Menu-->
      </div>
    </div>
    <!--end::Header-->

    <!--begin::Body-->
    <div class="card-body py-3">
      <!--begin::Table container-->
      <div class="table-responsive">
        <!--begin::Table-->
        <table
          class="table table-row-bordered table-row-gray-100 align-middle gs-0 gy-3"
        >
          <!--begin::Table head-->
          <thead>
          <tr class="fw-bold text-muted">
            <th class="w-25px">
              <div
                class="form-check form-check-sm form-check-custom form-check-solid"
              >
                <input
                  class="form-check-input"
                  type="checkbox"
                  @change="
                      checkedRows.length === 15
                        ? (checkedRows.length = 0)
                        : (checkedRows = [0, 1, 2, 3, 4, 5,6,7,8,9,10,11,12,13,14,15])
                    "
                />
              </div>
            </th>
            <th class="min-w-120px">城市</th>
            <th class="min-w-10px">日期</th>
            <th class="min-w-120px">最高温</th>
            <th class="min-w-120px">最低温</th>
            <th class="min-w-120px">天气</th>
            <th class="min-w-120px">风向</th>
            <th class="min-w-120px">风力</th>
            <th class="min-w-100px text-end">操作</th>
          </tr>
          </thead>
          <!--end::Table head-->

          <!--begin::Table body-->
          <tbody>
          <template v-for="(item, index) in paginatedList" :key="index">
            <tr>
              <td>
                <div
                  class="form-check form-check-sm form-check-custom form-check-solid"
                >
                  <input
                    class="form-check-input widget-13-check"
                    type="checkbox"
                    :value="index"
                    v-model="checkedRows"
                  />
                </div>
              </td>

              <td>
                <a
                  href="#"
                  class="text-gray-900 fw-bold text-hover-primary fs-6"
                >{{ item.cityName }}</a
                >
              </td>

              <td>
                <a
                  href="#"
                  class="text-gray-900 fw-bold text-hover-primary d-block mb-1 fs-6"
                >{{ formatDate(item.date)}}</a
                >
                <span class="text-muted fw-semibold text-muted d-block fs-7"
                ></span
                >
              </td>

              <td>
                <a
                  href="#"
                  class="text-gray-900 fw-bold text-hover-primary d-block mb-1 fs-6"
                >{{ item.temperatureHigh }}</a
                >
                <span class="text-muted fw-semibold text-muted d-block fs-7"
                ></span
                >
              </td>

              <td>
                <a
                  href="#"
                  class="text-gray-900 fw-bold text-hover-primary d-block mb-1 fs-6"
                >{{ item.temperatureLow}}</a
                >
                <span
                  class="text-muted fw-semibold text-muted d-block fs-7"
                ></span
                >
              </td>

              <td class="text-gray-900 fw-bold text-hover-primary fs-6">
                {{ item.weatherType }}
              </td>

              <td class="text-gray-900 fw-bold text-hover-primary fs-6">
                  {{ item.windDirection }}
              </td>

              <td class="text-gray-900 fw-bold text-hover-primary fs-6">
                {{ item.windLevel}}
              </td>

              <td class="text-end">
                <a
                  href="#"
                  class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1"
                >
                  <KTIcon icon-name="switch" icon-class="fs-3" />
                </a>

                <a
                  href="#"
                  class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1"
                >
                  <KTIcon icon-name="pencil" icon-class="fs-3" />
                </a>

                <a
                  href="#"
                  class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm"
                  @click="deleteWeather(item.id)"
                >
                  <KTIcon icon-name="trash" icon-class="fs-3" />
                </a>
              </td>
            </tr>
          </template>
          </tbody>
          <!--end::Table body-->
        </table>
        <!--end::Table-->
      </div>
      <!--end::Table container-->
    </div>
    <!--begin::Body-->

    <!-- 分页控制栏 -->

    <!-- 每页显示条目数选择 -->
    <div class="mt-3" style="margin-left: 5rem">
    <label for="itemsPerPage">每页显示</label>
    <select v-model="itemsPerPage" @change="itemsPerPageChanged(itemsPerPage)">
      <option v-for="option in itemsPerPageOptions" :key="option" :value="option">
        {{ option }} 条
      </option>
    </select>
  </div>
    <div class="pagination" style="margin-bottom: 1rem;  display: flex;justify-content: center;align-items: center;">
      <button :disabled="currentPage === 1" @click="currentPage--" style="background:#17C653;color: white ;  border: none;cursor: pointer;border-radius: 0.5rem">上一页</button>
      <span>第 {{ currentPage }} 页 / 共 {{ totalPages }} 页</span>
      <button :disabled="currentPage === totalPages" @click="currentPage++" style="background:#17C653;color: white ;  border:none;cursor: pointer;border-radius: 0.5rem">下一页</button>
    </div>




  </div>
  <!--end::Tables Widget 13-->
</template>

<script lang="ts">
import { getAssetPath } from "@/core/helpers/assets";
import { defineComponent, ref, onMounted, onUnmounted, nextTick, computed } from "vue";
import axios from "axios"; // 导入 axios
import { saveAs } from "file-saver";
import Dropdown2 from "@/components/dropdown/Dropdown2.vue";
import PartialMain from "@/layouts/default-layout/components/search/partials/Main.vue";
import Results from "@/layouts/default-layout/components/search/partials/Results.vue";
import Empty from "@/layouts/default-layout/components/search/partials/Empty.vue";
import MenuComponent from "@/components/menu/MenuComponent.vue";
import KTIcon from "@/core/helpers/kt-icon/KTIcon.vue";


export default defineComponent({
  name: "Weather",
  components: {
    KTIcon,
    MenuComponent,
    Empty,
    Results,
    PartialMain,
    Dropdown2,
  },
  props: {
    widgetClasses: String,
  },
  setup() {
    const todayWeather=ref('');
    const isLoading = ref(false);
    const list =ref([]);
    const cityFortime = ref('');
    const city = ref('');
    const date = ref ('');
    // 响应式的 `weather` 对象
    const Status = ref("未定时");
    const time = ref('');
    const checkedRows = ref<Array<number>>([]);
    let timer;
    let count=0;

    const currentPage = ref(1); // 当前页码
    const itemsPerPage = ref(10); // 每页显示的条目数
    const itemsPerPageOptions = ref([5, 10, 15, 20]); // 可选择的每页条目数

    //分页
    // 计算分页数据
    const paginatedList = computed(() => {
      const start = (currentPage.value - 1) * itemsPerPage.value;
      const end = currentPage.value * itemsPerPage.value;
      return list.value.slice(start, end); // 获取当前页的数据
    });

    // 计算总页数
    const totalPages = computed(() => {
      return Math.ceil(list.value.length / itemsPerPage.value);
    });

    // 页码变化时的处理方法
    const pageChanged = (newPage) => {
      currentPage.value = newPage; // 更新当前页码
    };

    // 每页条目数变化时的处理方法
    const itemsPerPageChanged = (newItemsPerPage) => {
      itemsPerPage.value = newItemsPerPage; // 更新每页条目数
      currentPage.value = 1; // 重置为第一页
    };

    // 格式化日期为 'yyyy-MM-dd'
    const formatDate = (dateStr) => {
      const date = new Date(dateStr);
      return date.toLocaleDateString('en-CA');  // 使用 'en-CA' 格式输出 yyyy-MM-dd
    };

    const today = new Date();
    const formattedDate = today.toISOString().split('T')[0]; // 'YYYY-MM-DD'
    console.log("today weather:"+formattedDate);

    const getTodayWeather = (list) =>{
      for(const item of list) {
        if(formattedDate=== formatDate(item.date) && city.value+'市'===item.cityName){
          todayWeather.value=item;
          console.log("today weather:"+todayWeather.value);
          return
        }
      }
    }

    const startTimer = () => {

      const interval = parseInt(time.value); // 将用户输入的时间间隔转为数字
      if (isNaN(interval) || interval <= 0) {
        alert("请输入有效的时间间隔（正整数）！");
        return;
      }

      Status.value = "正在定时";

      timer = setInterval(fetchWeather, interval * 1000); // 按用户输入时间间隔执行
      console.log("定时器已启动，每隔", interval, "秒执行一次");
    };

    const stopTimer = () => {

      Status.value="停止定时";
      if (timer) {
        clearInterval(timer);
        timer = null;

        console.log('定时器已停止');
      }
    };

    const getTimer=()=>{
      if (!cityFortime.value) {
        alert("请输入需要定时的城市名称！");
        return;
      }
      if (!time.value || isNaN(parseInt(time.value)) || parseInt(time.value) <= 0) {
        alert("请输入有效的时间间隔（正整数）！");
        return;
      }

      if (count === 0) {

        // 先清空输入框
        city.value = '';
        date.value = '';
        // 等待 Vue 响应式更新完成后，再设置为 cityFortime 的值
        nextTick(() => {
          city.value = cityFortime.value; // 将定时城市同步到查询城市
        });

        isLoading.value = true; // 开始加载
        startTimer();
        city.value = cityFortime.value; // 将定时城市同步到查询城市
        count = 1;
      } else {
        stopTimer();
        count = 0;
      }
    }

    onUnmounted(() => {
      stopTimer(); // 清理定时器
    });

    const fetchWeather = async ()=>{

      try {
        isLoading.value = true; // 开始加载
        // 构建请求参数
        let url = '/weather/query?';
        if (cityFortime.value) {
          url += `city=${cityFortime.value}`;
        }

        // 发起请求
        const response = await axios.get(url);
        list.value=response.data;
        getTodayWeather(list.value);
      } catch (error) {
        console.error('Weather data fetch failed:', error);
      }finally {
        isLoading.value = false; // 加载结束
      }
    }

    const fetchWeatherData = async () => {
      if (!city.value && !date.value) {
        alert('请输入城市名称或日期');
        return;
      }

      try {
        isLoading.value = true; // 开始加载
        // 构建请求参数
        let url = '/weather/query?';
        if (city.value) {
          url += `city=${city.value}`;
        }
        if (date.value) {
          url += `&date=${date.value}`;
        }

        // 发起请求
        const response = await axios.get(url);
        const data=response.data;
        console.log("data:"+data);
        list.value=data;
        console.log("list:"+list.value);
        console.log("date:"+date.value);
        getTodayWeather(list.value);
      } catch (error) {
        console.error('Weather data fetch failed:', error);
      }finally {
        isLoading.value = false; // 加载结束
      }
    };
    const deleteWeather = async (id: number) => {
      try {
        isLoading.value = true; // 开始加载
        let url = `/weather/delete/` + id;

        // 添加查询参数，确保格式正确
        if (city.value) {
          url += `?city=${encodeURIComponent(city.value)}`;
        }
        if (date.value) {
          // 如果 url 已经有查询参数，使用 '&' 拼接
          url += city.value ? `&date=${encodeURIComponent(date.value)}` : `?date=${encodeURIComponent(date.value)}`;
        }

        console.log("url=" + url);

        const response = await axios.delete(url);

        console.log(response.data);

        if (!response.data.isEmpty) {
          list.value = response.data;  // 使用 data 字段来更新列表
        } else {
          alert("删除失败，id=" + id);
        }
      } catch (error) {
        console.error('Weather data fetch delete failed:', error);
      }
      finally {
        isLoading.value = false; // 加载结束
      }
    };

    //清空
    const clearData=()=>{
      list.value=[];
    }

    //下载
    const downloadData = async () => {
      try {
        // 向后端请求文件数据
        const response = await axios.get('/weather/download', {
          responseType: 'blob', // 以 blob 格式接收文件
        });

        // 使用 FileSaver.js 保存文件
        const contentDisposition = response.headers['content-disposition'];
        const filename = contentDisposition
          ? contentDisposition.split('filename=')[1]
          : 'weather.zip'; // 默认文件名

        saveAs(response.data, filename); // 使用 FileSaver.js 下载文件
      } catch (error) {
        console.error("下载失败", error);
      }
    };

    // 组件挂载时加载数据
    onMounted(() => {
      fetchWeather()
    })

    return {
      cityFortime,
      deleteWeather,
      date,
      city,
      list,
      checkedRows,
      getAssetPath,
      fetchWeatherData,
      formatDate,
      Status,
      time,
      getTimer,
      isLoading,
      todayWeather,
      downloadData,
      clearData,
      currentPage, // 当前页码
      itemsPerPage, // 每页显示的条目数
      paginatedList,
      totalPages,
      pageChanged,
      itemsPerPageOptions,
      itemsPerPageChanged
    };
  },
});
</script>
