<template>
  <div :class="widgetClasses" class="card">
    <div class="card-header border-0 pt-5">
      <h3 class="card-title align-items-start flex-column">
        <span class="card-label fw-bold fs-3 mb-1">RSS Sources</span>
        <span class="text-muted mt-1 fw-semibold fs-7">Manage your RSS feeds</span>
      </h3>
      <div class="card-toolbar">
        <a href="#" class="btn btn-sm btn-light-primary" @click="addNewSource">
          <KTIcon icon-name="plus" icon-class="fs-2" />
          Add New Source
        </a>
      </div>
    </div>

    <div class="card-body py-3">
      <div class="table-responsive">
        <table class="table align-middle gs-0 gy-4">
          <thead>
          <tr class="fw-bold text-muted bg-light">
            <th class="ps-4 min-w-125px rounded-start">Source Name</th>
            <th class="min-w-100px">URL</th>
            <th class="min-w-100px">Category</th>
            <th class="min-w-125px">Last Fetch</th>
            <th class="min-w-20px">Status</th>
            <th class="min-w-20px text-end rounded-end">Actions</th>
          </tr>
          </thead>
          <tbody>
          <tr v-for="source in rssSources" :key="source.sourceId">
            <td>
              <div class="d-flex align-items-center">
<!--                TODO:SETICON-->
<!--                <div class="symbol symbol-50px me-5">-->
<!--                  <img :src="getSourceIcon(source.url)" class="" alt="" />-->
<!--                </div>-->
                <div class="d-flex justify-content-start flex-column">
                  <a href="#" class="text-gray-900 fw-bold text-hover-primary mb-1 fs-6">
                    {{ source.name }}
                  </a>
                  <span class="text-muted fw-semibold text-muted d-block fs-7">
                      {{ source.sourceType }}
                    </span>
                </div>
              </div>
            </td>
            <td>
              <a :href="source.url" target="_blank" class="text-gray-900 fw-bold text-hover-primary d-block mb-1 fs-6">
                {{ truncateUrl(source.url) }}
              </a>
            </td>
            <td>
              <span class="text-gray-900 fw-bold d-block mb-1 fs-6">{{ source.category }}</span>
            </td>
            <td>
              <span class="text-gray-900 fw-bold d-block mb-1 fs-6">{{ formatDate(source.lastFetchTime) }}</span>
            </td>
            <td>
                <span :class="`badge badge-light-${getStatusColor(source.isActive)} fs-7 fw-bold`">
                  {{ source.isActive ? 'Active' : 'Inactive' }}
                </span>
            </td>
            <td class="text-end">
              <a href="#" class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1" @click="viewDetails(source)">
                <KTIcon icon-name="eye" icon-class="fs-3" />
              </a>
              <a href="#" class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1" @click="editSource(source)">
                <KTIcon icon-name="pencil" icon-class="fs-3" />
              </a>
              <a href="#" class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm" @click="deleteSource(source)">
                <KTIcon icon-name="trash" icon-class="fs-3" />
              </a>
            </td>
          </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import {defineComponent, onMounted, type Ref, ref} from "vue";
import { getAssetPath } from "@/core/helpers/assets";
import apiService from "@/core/services/ApiService";
interface RssSource {
  sourceId: number;
  name: string;
  url: string;
  category: string;
  isActive: boolean;
  lastFetchTime: string;
  sourceType: string;
}



export default defineComponent({
  name: "rss-sources-table",
  props: {
    widgetClasses: String,
  },
  setup() {
    const rssSources: Ref<RssSource[]>  = ref([]);

    const fetchRssSources = async () => {
      try {
        const response = await apiService.query('/rss-sources',{});
        rssSources.value = response.data;
      } catch (error) {
        console.error("Error fetching RSS sources:", error);
      }
    };

    onMounted(fetchRssSources);

    const getSourceIcon = (url: string) => {
      // Logic to get favicon or default icon
      return `https://www.google.com/s2/favicons?domain=${url}`;
    };

    const truncateUrl = (url: string) => {
      return url.length > 30 ? url.substring(0, 30) + '...' : url;
    };

    const formatDate = (date: string) => {
      return new Date(date).toLocaleString();
    };

    const getStatusColor = (isActive: boolean) => {
      return isActive ? 'success' : 'danger';
    };

    const viewDetails = (source: any) => {
      // Implement view details logic
      console.log("View details for:", source);
    };

    const editSource = (source: any) => {
      // Implement edit logic
      console.log("Edit source:", source);
    };

    const deleteSource = (source: any) => {
      // Implement delete logic
      console.log("Delete source:", source);
    };

    const addNewSource = () => {
      // Implement add new source logic
      console.log("Add new source");
    };

    return {
      rssSources,
      getSourceIcon,
      truncateUrl,
      formatDate,
      getStatusColor,
      viewDetails,
      editSource,
      deleteSource,
      addNewSource,
    };
  },
});
</script>
