<template>
  <div class="card card-flush pt-3 mb-5 mb-lg-10">
    <!--begin::Card header-->
    <div class="card-header">
      <!--begin::Card title-->
      <div class="card-title">
        <h2 class="fw-bold">天气搜索</h2>
      </div>
      <!--begin::Card title-->
    </div>
    <!--end::Card header-->

    <!--begin::Card body-->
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
                  v-model="city"
                  placeholder="请输入城市名称"
                />
              </td>
              <td>
                <input
                  type="text"
                  class="form-control form-control-solid"
                  name="date"
                  value=""
                  v-model="date"
                  placeholder="请输入日期"
                />
              </td>
              <td class="text-end">
                <button
                  type="button"
                  class="btn btn-icon btn-flex btn-active-light-primary w-30px h-30px me-3"
                  data-kt-action="field_remove"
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
        <button
          type="button"
          class="btn btn-light-primary me-auto"
          id="kt_create_new_custom_fields_add"
          @click="fetchWeatherData"
        >
          搜索
        </button>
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
            <th class="min-w-100px text-end">操作</th>
          </tr>
          </thead>
          <!--end::Table head-->

          <!--begin::Table body-->
          <tbody>
          <template v-for="(item, index) in list" :key="index">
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
                >{{ item.city_name }}</a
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
                >{{ item.temperature_high }}</a
                >
                <span class="text-muted fw-semibold text-muted d-block fs-7"
                ></span
                >
              </td>

              <td>
                <a
                  href="#"
                  class="text-gray-900 fw-bold text-hover-primary d-block mb-1 fs-6"
                >{{ item.temperature_low}}</a
                >
                <span
                  class="text-muted fw-semibold text-muted d-block fs-7"
                ></span
                >
              </td>

              <td class="text-gray-900 fw-bold text-hover-primary fs-6">
                {{ item.weather_type }}
              </td>

              <td class="text-gray-900 fw-bold text-hover-primary fs-6">
                  {{ item.wind_direction }}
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
  </div>
  <!--end::Tables Widget 13-->
</template>

<script lang="ts">
import { getAssetPath } from "@/core/helpers/assets";
import { defineComponent, ref, reactive } from 'vue';
import axios from 'axios'; // 导入 axios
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
    const city = ref('');
    const date = ref ('');
    // 响应式的 `weather` 对象

    const checkedRows = ref<Array<number>>([]);

    // 格式化日期为 'yyyy-MM-dd'
    const formatDate = (dateStr) => {
      const date = new Date(dateStr);
      return date.toLocaleDateString('en-CA');  // 使用 'en-CA' 格式输出 yyyy-MM-dd
    };


    const list =ref([]);
    const fetchWeatherData = async () => {
      if (!city.value && !date.value) {
        alert('请输入城市名称或日期');
        return;
      }

      try {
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
      } catch (error) {
        console.error('Weather data fetch failed:', error);
      }
    };
    const deleteWeather = async (id: number) => {
      try {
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
    };


    return {
      deleteWeather,
      date,
      city,
      list,
      checkedRows,
      getAssetPath,
      fetchWeatherData,
      formatDate
    };
  },
});
</script>
