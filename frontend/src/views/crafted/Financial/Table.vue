<template>
  <div class="row g-5 g-xl-8">
    <div class="col-xl-8">

    </div>

      <div class="col-xl-2">
        <!--begin::Input group-->
        <div class="form-floating mb-7">
          <input type="email" class="form-control" id="floatingInput" placeholder="name@example.com"/>
          <label for="floatingInput">Email address</label>
        </div>
        <!--end::Input group-->
      </div>
    <div class="col-xl-2">
      <a href="#" class="btn btn-light-primary">Primary</a>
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
import { defineComponent } from "vue";

import ChartsWidget3 from "@/components/widgets/charts/Widget3.vue";
import ChartsWidget4 from "@/components/widgets/charts/Widget4.vue";


export default defineComponent({
  name: "widgets-chart",
  components: {
    ChartsWidget3,
    ChartsWidget4,

  },
});
</script>
