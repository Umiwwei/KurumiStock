<template>
  <div class="kc-page">
    <el-segmented v-model="tab" :options="tabs" class="sources-tabs" />
    <SourcesTab v-if="tab === 'sources'" />
    <FetchLogsTab v-else />
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue";
import SourcesTab from "@/views/admin/news/SourcesTab.vue";
import FetchLogsTab from "@/views/admin/news/FetchLogsTab.vue";

const tabs = [
  { label: "订阅源", value: "sources" },
  { label: "抓取记录", value: "logs" },
];
const tab = ref("sources");
</script>

<style scoped>
.sources-tabs {
  align-self: flex-start;
}
</style>
