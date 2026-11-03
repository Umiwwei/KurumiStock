import { createApp } from "vue";
import { createPinia } from "pinia";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import VueApexCharts from "vue3-apexcharts";
import App from "./App.vue";
import router from "./router";
import ApiService from "@/core/services/ApiService";

const app = createApp(App);

app.use(createPinia());
app.use(router);
app.use(ElementPlus, { locale: zhCn });
app.use(VueApexCharts);

ApiService.init(app);

app.mount("#app");
