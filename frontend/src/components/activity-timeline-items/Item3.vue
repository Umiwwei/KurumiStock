<template>
  <!--begin::Timeline item-->
  <div class="timeline-item">
    <!--begin::Timeline line-->
    <div class="timeline-line w-40px"></div>
    <!--end::Timeline line-->

    <!--begin::Timeline icon-->
    <div class="timeline-icon symbol symbol-circle symbol-40px">
      <div class="symbol-label bg-light">
        <KTIcon icon-name="upload" icon-class="fs-2 text-gray-500" />
      </div>
    </div>
    <!--end::Timeline icon-->

    <!--begin::Timeline content-->
    <div class="timeline-content mb-10 mt-n1">
      <!--begin::Timeline heading-->
      <div class="mb-5 pe-3">
        <!--begin::Title-->
        <a
            href="#"
            class="fs-5 fw-semibold text-gray-800 text-hover-primary mb-2"
        >3 New Incoming Trading Files:</a
        >
        <!--end::Title-->

        <!--begin::Description-->
        <div class="d-flex align-items-center mt-1 fs-6">
          <!--begin::Info-->
          <div class="text-muted me-2 fs-7">Uploaded at 10:30 PM by</div>
          <!--end::Info-->

          <!--begin::User-->
          <div
              class="symbol symbol-circle symbol-25px"
              data-bs-toggle="tooltip"
              data-bs-boundary="window"
              data-bs-placement="top"
              title="Emma Watson"
          >
            <img :src="getAssetPath('media/avatars/300-19.jpg')" alt="img" />
          </div>
          <!--end::User-->
        </div>
        <!--end::Description-->
      </div>
      <!--end::Timeline heading-->

      <!--begin::Timeline details-->
      <div class="overflow-auto pb-5">
        <div
            class="d-flex align-items-center border border-dashed border-gray-300 rounded min-w-700px p-5"
        >
          <!--begin::Item-->
          <div class="d-flex flex-aligns-center pe-10 pe-lg-20">
            <!--begin::Icon-->
            <img
                alt=""
                class="w-30px me-3"
                :src="getAssetPath('media/svg/files/pdf.svg')"
            />
            <!--end::Icon-->

            <!--begin::Info-->
            <div class="ms-1 fw-semibold">
              <!--begin::Desc-->
              <a href="#" class="fs-6 text-hover-primary fw-bold"
              >Trading Strategy Document</a
              >
              <!--end::Desc-->

              <!--begin::Number-->
              <div class="text-gray-500">1.5mb</div>
              <!--end::Number-->
            </div>
            <!--end::Info-->
          </div>
          <!--end::Item-->

          <!--begin::Item-->
          <div class="d-flex flex-aligns-center pe-10 pe-lg-20">
            <!--begin::Icon-->
            <img
                alt=""
                class="w-30px me-3"
                :src="getAssetPath('media/svg/files/doc.svg')"
            />
            <!--end::Icon-->

            <!--begin::Info-->
            <div class="ms-1 fw-semibold">
              <!--begin::Desc-->
              <a href="#" class="fs-6 text-hover-primary fw-bold"
              >Market Analysis 2023</a
              >
              <!--end::Desc-->

              <!--begin::Number-->
              <div class="text-gray-500">45kb</div>
              <!--end::Number-->
            </div>
            <!--end::Info-->
          </div>
          <!--end::Item-->

          <!--begin::Item-->
          <div class="d-flex flex-aligns-center">
            <!--begin::Icon-->
            <img
                alt=""
                class="w-30px me-3"
                :src="getAssetPath('media/svg/files/excel.svg')"
            />
            <!--end::Icon-->

            <!--begin::Info-->
            <div class="ms-1 fw-semibold">
              <!--begin::Desc-->
              <a href="#" class="fs-6 text-hover-primary fw-bold"
              >Trade Log 2023</a
              >
              <!--end::Desc-->

              <!--begin::Number-->
              <div class="text-gray-500">5mb</div>
              <!--end::Number-->
            </div>
            <!--end::Icon-->
          </div>
          <!--end::Item-->
        </div>
      </div>
      <!--end::Timeline details-->
    </div>
    <!--end::Timeline content-->
  </div>
  <!--end::Timeline item-->
</template>

<script lang="ts">
import { getAssetPath } from "@/core/helpers/assets";
import { defineComponent } from "vue";

export default defineComponent({
  name: "trading-files",
  components: {},
  setup() {
    return {
      getAssetPath,
    };
  },
});
</script>

