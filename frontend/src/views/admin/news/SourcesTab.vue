<template>
  <KcPanel
    title="RSS 源"
    :subtitle="`${sources.length} 个源，启用 ${activeCount} 个`"
    flush
  >
    <template #actions>
      <el-input
        v-model="keyword"
        :prefix-icon="Search"
        clearable
        placeholder="按名称、地址或分类筛选"
        class="kc-toolbar__search"
      />
      <el-button
        v-if="isAdmin"
        type="primary"
        :icon="Plus"
        @click="dialog?.open()"
      >
        添加 RSS 源
      </el-button>
    </template>

    <el-table v-loading="loading" :data="filtered" empty-text="暂无 RSS 源">
      <el-table-column prop="name" label="名称" min-width="140" sortable />
      <el-table-column label="地址" min-width="260">
        <template #default="{ row }">
          <el-link
            v-if="safeExternalUrl(row.url)"
            :href="safeExternalUrl(row.url)"
            target="_blank"
            rel="noopener noreferrer"
            type="primary"
          >
            {{ row.url }}
          </el-link>
          <span v-else>{{ row.url }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="category" label="分类" width="120" sortable />
      <el-table-column label="上次抓取" width="160">
        <template #default="{ row }">{{
          formatDateTime(row.lastFetchTime) || "—"
        }}</template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="row.isActive ? 'success' : 'info'" disable-transitions>
            {{ row.isActive ? "启用" : "停用" }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column v-if="isAdmin" label="操作" width="150" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="dialog?.open(row)"
            >编辑</el-button
          >
          <el-button
            link
            :type="row.isActive ? 'danger' : 'success'"
            @click="toggleActive(row)"
          >
            {{ row.isActive ? "停用" : "启用" }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </KcPanel>

  <RssSourceDialog ref="dialog" :saving="saving" @save="save" />
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Plus, Search } from "@element-plus/icons-vue";
import ApiService from "@/core/services/ApiService";
import { useAuthStore } from "@/stores/auth";
import { formatDateTime, safeExternalUrl } from "@/core/helpers/format";
import KcPanel from "@/components/ui/KcPanel.vue";
import RssSourceDialog from "@/views/admin/news/RssSourceDialog.vue";
import type { RssSource } from "@/views/news/types";

// 增改、启停只有管理员能做（后端 RssController 上有 @PreAuthorize）
const isAdmin = computed(() => !!useAuthStore().user.admin);

const sources = ref<RssSource[]>([]);
const loading = ref(false);
const saving = ref(false);
const keyword = ref("");
const dialog = ref<InstanceType<typeof RssSourceDialog>>();

const activeCount = computed(
  () => sources.value.filter((s) => s.isActive).length
);

const filtered = computed(() => {
  const k = keyword.value.trim().toLowerCase();
  if (!k) return sources.value;
  return sources.value.filter((s) =>
    [s.name, s.url, s.category].some((v) => v?.toLowerCase().includes(k))
  );
});

async function load() {
  loading.value = true;
  try {
    const { data } = await ApiService.query("/rss/sources", {});
    sources.value = Array.isArray(data) ? data : [];
  } catch {
    ElMessage.error("加载 RSS 源失败");
  } finally {
    loading.value = false;
  }
}

async function save(source: RssSource) {
  saving.value = true;
  try {
    if (source.sourceId) {
      await ApiService.put(`/rss/source/${source.sourceId}`, source);
    } else {
      await ApiService.post("/rss/source", source);
    }
    ElMessage.success("已保存");
    dialog.value?.close();
    await load();
  } catch {
    ElMessage.error("保存失败");
  } finally {
    saving.value = false;
  }
}

async function toggleActive(source: RssSource) {
  const enable = !source.isActive;
  if (!enable) {
    const ok = await ElMessageBox.confirm(
      `停用后不再抓取「${source.name}」，已抓到的文章会保留。`,
      "停用 RSS 源",
      { type: "warning", confirmButtonText: "停用", cancelButtonText: "取消" }
    ).catch(() => false);
    if (!ok) return;
  }
  try {
    if (enable) {
      await ApiService.put(`/rss/source/${source.sourceId}`, {
        ...source,
        isActive: true,
      });
    } else {
      await ApiService.put(`/rss/source/${source.sourceId}/disable`, {});
    }
    source.isActive = enable;
    ElMessage.success(enable ? "已启用" : "已停用");
  } catch {
    ElMessage.error("操作失败");
  }
}

onMounted(load);
</script>
