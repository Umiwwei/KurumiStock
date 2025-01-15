<template>
  <div class="aside-primary d-flex flex-column align-items-lg-center flex-row-auto">
    <div
        class="aside-logo d-none d-lg-flex flex-column align-items-center flex-column-auto py-10"
        id="kt_aside_logo"
    >
      <a href="#">
        <img
            alt="Logo"
            :src="getAssetPath('media/logos/demo7.svg')"
            class="h-30px"
        />
      </a>
    </div>

    <div
        class="aside-nav d-flex flex-column align-items-center flex-column-fluid w-100 pt-5 pt-lg-0"
        id="kt_aside_nav"
    >
      <div
          class="hover-scroll-y mb-10"
          data-kt-scroll="true"
          data-kt-scroll-activate="{default: false, lg: true}"
          data-kt-scroll-height="auto"
          data-kt-scroll-wrappers="#kt_aside_nav"
          data-kt-scroll-dependencies="#kt_aside_logo, #kt_aside_footer"
          data-kt-scroll-offset="0px"
      >
        <ul class="nav flex-column">
          <li
              @click="goToDashboardFullscreen"
              class="nav-item mb-2"
              data-bs-toggle="tooltip"
              data-bs-trigger="hover"
              data-bs-placement="right"
              data-bs-dismiss="click"
              data-bs-original-title="Projects"
          >
            <a
                class="nav-link btn btn-icon btn-active-color-primary btn-color-gray-500 btn-active-light active"
                data-bs-toggle="tab"
                href="#kt_aside_nav_tab_projects"
            >
              <KTIcon icon-name="element-11" icon-class="fs-2x" />
            </a>
          </li>

          <li
              @click="enableSecondarySidebar"
              class="nav-item mb-2"
              data-bs-toggle="tooltip"
              data-bs-trigger="hover"
              data-bs-placement="right"
              data-bs-dismiss="click"
              data-bs-original-title="Menu"
          >
            <a
                class="nav-link btn btn-icon btn-active-color-primary btn-color-gray-500 btn-active-light"
                data-bs-toggle="tab"
                href="#kt_aside_nav_tab_menu"
            >
              <KTIcon icon-name="briefcase" icon-class="fs-2x" />
            </a>
          </li>
        </ul>
      </div>
    </div>

    <!-- 底部功能区保持不变 -->
    <div
        class="aside-footer d-flex flex-column align-items-center flex-column-auto"
        id="kt_aside_footer"
    >
      <!-- 底部内容 -->
      <div class="d-flex align-items-center mb-10" id="kt_header_user_menu_toggle">
        <div
            class="cursor-pointer symbol symbol-40px"
            data-kt-menu-trigger="click"
            data-kt-menu-overflow="true"
            data-kt-menu-placement="top-start"
            data-kt-menu-flip="top-end"
            data-bs-toggle="tooltip"
            data-bs-placement="right"
            data-bs-dismiss="click"
            title="User profile"
        >
          <img :src="getAssetPath('media/avatars/300-1.jpg')" alt="metronic" />
        </div>
        <KTUserMenu></KTUserMenu>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { getAssetPath } from "@/core/helpers/assets";
import { defineComponent } from "vue";
import { useRouter } from "vue-router";
import KTUserMenu from "@/layouts/default-layout/components/menus/UserAccountMenu.vue";

export default defineComponent({
  name: "kt-aside-primary",
  components: {
    KTUserMenu,
  },
  setup() {
    const router = useRouter();

    const goToDashboardFullscreen = () => {
      // 跳转到仪表板
      router.push('/dashboard');

      //
      document.body.setAttribute("data-kt-aside-minimize", "on");

      // 尝试进入全屏模式
      const elem = document.documentElement;
      if (elem.requestFullscreen) {
        elem.requestFullscreen();
      }
      // 兼容不同浏览器的全屏API
      else if ((elem as any).mozRequestFullScreen) { // Firefox
        (elem as any).mozRequestFullScreen();
      }
      else if ((elem as any).webkitRequestFullscreen) { // Chrome, Safari and Opera
        (elem as any).webkitRequestFullscreen();
      }
      else if ((elem as any).msRequestFullscreen) { // IE/Edge
        (elem as any).msRequestFullscreen();
      }
    };

    const enableSecondarySidebar = () => {
      document.body.setAttribute("data-kt-aside-minimize", "off");
    };

    return {
      getAssetPath,
      goToDashboardFullscreen,
      enableSecondarySidebar,
    };
  },
});
</script>