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
