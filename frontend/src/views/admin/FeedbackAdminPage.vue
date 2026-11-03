<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--stats">
      <KcStat
        label="全部反馈"
        :icon="Tickets"
        tone="info"
        :value="items.length"
        :loading="loading"
      />
      <KcStat
        label="建议反馈"
        :icon="ChatLineSquare"
        tone="brand"
        :value="countOf('survey')"
        :loading="loading"
      />
      <KcStat
        label="投诉"
        :icon="WarningFilled"
        tone="rise"
        :value="countOf('complaint')"
        :loading="loading"
      />
      <KcStat
        label="近 7 天"
        :icon="Calendar"
        tone="violet"
        :value="recentCount"
        :loading="loading"
      />
    </div>

    <KcPanel title="用户反馈" flush>
      <template #actions>
        <el-segmented v-model="type" :options="typeFilters" />
        <el-input
          v-model="keyword"
          :prefix-icon="Search"
          placeholder="搜索内容或用户"
          clearable
          class="kc-toolbar__search"
        />
        <el-button :icon="Refresh" circle :loading="loading" @click="load" />
      </template>

      <el-table v-loading="loading" :data="paged" empty-text="暂无反馈">
        <el-table-column label="用户" min-width="140">
          <template #default="{ row }">
            <div class="user-cell">
              <KcAvatar :name="nameOf(row.userId)" :size="28" />
              <span>{{ nameOf(row.userId) }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="110">
          <template #default="{ row }">
            <el-tag
              size="small"
              :type="row.type === 'complaint' ? 'danger' : 'success'"
              effect="plain"
              >{{ feedbackTypeLabel(row.type) }}</el-tag
            >
          </template>
        </el-table-column>
        <el-table-column label="内容" min-width="360">
          <template #default="{ row }">
            <span class="content-cell">{{ row.content }}</span>
          </template>
        </el-table-column>
        <el-table-column label="提交时间" min-width="160">
          <template #default="{ row }">{{
            formatDateTime(row.createTime)
          }}</template>
        </el-table-column>
      </el-table>
      <div class="kc-pagination admin-pager">
        <el-pagination
          v-model:current-page="page"
          :page-size="PAGE_SIZE"
          :total="filtered.length"
          layout="total, prev, pager, next"
          hide-on-single-page
        />
      </div>
    </KcPanel>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  Calendar,
  ChatLineSquare,
  Refresh,
  Search,
  Tickets,
  WarningFilled,
} from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcStat from "@/components/ui/KcStat.vue";
import KcAvatar from "@/components/ui/KcAvatar.vue";
import { getAllFeedback } from "@/api/admin";
import { feedbackTypeLabel, type Feedback } from "@/api/personal";
import {
  fetchProfiles,
  type PublicProfile,
} from "@/core/services/ProfileService";
import { formatDateTime } from "@/core/helpers/format";

const PAGE_SIZE = 15;
const items = ref<Feedback[]>([]);
const profiles = ref(new Map<number, PublicProfile>());
const loading = ref(true);
const type = ref("");
const keyword = ref("");
const page = ref(1);
const typeFilters = [
  { label: "全部", value: "" },
  { label: "建议", value: "survey" },
  { label: "投诉", value: "complaint" },
];

const nameOf = (id: number | string | undefined) =>
  profiles.value.get(Number(id))?.username ?? `用户${id ?? ""}`;
const countOf = (t: string) => items.value.filter((f) => f.type === t).length;
const recentCount = computed(() => {
  const since = Date.now() - 7 * 86_400_000;
  return items.value.filter(
    (f) => f.createTime && new Date(f.createTime).getTime() >= since
  ).length;
});

const filtered = computed(() => {
  const k = keyword.value.trim().toLowerCase();
  return [...items.value]
    .filter(
      (f) =>
        (!type.value || f.type === type.value) &&
        (!k ||
          f.content.toLowerCase().includes(k) ||
          nameOf(f.userId).toLowerCase().includes(k))
    )
    .sort((a, b) => (b.createTime ?? "").localeCompare(a.createTime ?? ""));
});
const paged = computed(() =>
  filtered.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE)
);
watch([type, keyword], () => (page.value = 1));

async function load() {
  loading.value = true;
  try {
    items.value = await getAllFeedback();
  } catch {
    ElMessage.error("加载反馈失败");
  } finally {
    loading.value = false;
  }
  try {
    const list = await fetchProfiles(items.value.map((f) => Number(f.userId)));
    profiles.value = new Map(list.map((p) => [p.userId, p]));
  } catch {
    // 拿不到资料时显示用户 ID
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
.user-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.content-cell {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.admin-pager {
  padding: 0 16px 16px;
}
</style>
