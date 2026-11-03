<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--stats">
      <KcStat
        label="累计抓取次数"
        :icon="Histogram"
        tone="info"
        :value="stats.totalFetches"
      />
      <KcStat
        label="成功率"
        :icon="CircleCheck"
        tone="brand"
        :value="`${stats.successRate}%`"
      />
    </div>

    <KcPanel title="抓取记录" flush>
      <template #actions>
        <el-select
          v-model="status"
          placeholder="全部状态"
          clearable
          style="width: 160px"
          @change="load(1)"
        >
          <el-option label="成功" value="SUCCESS" />
          <el-option label="失败" value="ERROR" />
        </el-select>
        <el-button :icon="Refresh" @click="load(page)">刷新</el-button>
        <el-button
          v-if="isAdmin"
          type="primary"
          :icon="Download"
          :loading="fetching"
          @click="triggerFetch"
        >
          立即抓取
        </el-button>
      </template>

      <el-table v-loading="loading" :data="records" empty-text="暂无抓取记录">
        <el-table-column label="RSS 源" min-width="160">
          <template #default="{ row }">{{ sourceName(row.sourceId) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag
              :type="isSuccess(row) ? 'success' : 'danger'"
              disable-transitions
            >
              {{ isSuccess(row) ? "成功" : "失败" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="文章数" width="90" align="right">
          <template #default="{ row }">{{ row.articlesFetched ?? 0 }}</template>
        </el-table-column>
        <el-table-column label="耗时" width="100" align="right">
          <template #default="{ row }">
            {{
              row.executionTimeMs != null ? `${row.executionTimeMs} ms` : "—"
            }}
          </template>
        </el-table-column>
        <el-table-column label="抓取时间" width="170">
          <template #default="{ row }">{{
            formatDateTime(row.fetchTime) || "—"
          }}</template>
        </el-table-column>
        <el-table-column label="错误信息" min-width="240">
          <template #default="{ row }">
            <div v-if="row.errorMessage" class="kc-error-cell">
              <span class="kc-error-cell__text">{{ row.errorMessage }}</span>
              <el-button link type="danger" @click="detail = row"
                >详情</el-button
              >
            </div>
            <span v-else class="kc-muted">—</span>
          </template>
        </el-table-column>
      </el-table>

      <el-pagination
        v-model:current-page="page"
        :page-size="pageSize"
        :total="total"
        layout="total, prev, pager, next"
        class="kc-pagination fetch-pager"
        hide-on-single-page
        @current-change="load"
      />
    </KcPanel>
  </div>

  <el-dialog
    :model-value="!!detail"
    title="抓取失败详情"
    width="560px"
    @close="detail = null"
  >
    <el-descriptions v-if="detail" :column="1" border label-width="96px">
      <el-descriptions-item label="RSS 源">{{
        sourceName(detail.sourceId)
      }}</el-descriptions-item>
      <el-descriptions-item label="抓取时间">{{
        formatDateTime(detail.fetchTime) || "—"
      }}</el-descriptions-item>
      <el-descriptions-item label="错误信息">
        <pre class="kc-error-text">{{ detail.errorMessage }}</pre>
      </el-descriptions-item>
    </el-descriptions>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import {
  CircleCheck,
  Download,
  Histogram,
  Refresh,
} from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcStat from "@/components/ui/KcStat.vue";
import ApiService from "@/core/services/ApiService";
import { useAuthStore } from "@/stores/auth";
import { formatDateTime } from "@/core/helpers/format";
import type { PageResult, RssFetchLog, RssSource } from "@/views/news/types";

const isAdmin = computed(() => !!useAuthStore().user.admin);

const records = ref<RssFetchLog[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = 10;
const status = ref("");
const loading = ref(false);
const fetching = ref(false);
const detail = ref<RssFetchLog | null>(null);
const sources = ref(new Map<number, string>());
const stats = ref({ totalFetches: 0, successRate: "0.00" });

const isSuccess = (r: RssFetchLog) => r.status?.toUpperCase() === "SUCCESS";
const sourceName = (id: number) => sources.value.get(id) ?? `源 #${id}`;

async function load(p = 1) {
  loading.value = true;
  try {
    const { data } = await ApiService.query("/rss/fetch-records", {
      params: { page: p, size: pageSize, status: status.value || undefined },
    });
    const result = data as PageResult<RssFetchLog>;
    records.value = result.records ?? [];
    total.value = result.total ?? 0;
    page.value = p;
  } catch {
    ElMessage.error("加载抓取记录失败");
  } finally {
    loading.value = false;
  }
}

async function loadSources() {
  try {
    const { data } = await ApiService.query("/rss/sources", {});
    sources.value = new Map(
      (data as RssSource[]).map((s) => [s.sourceId!, s.name])
    );
  } catch {
    // 拿不到源名称时显示编号
  }
}

async function loadStats() {
  try {
    const { data } = await ApiService.query("/rss/fetch-stats", {});
    stats.value = {
      totalFetches: data.totalFetches ?? 0,
      successRate: data.successRate ?? "0.00",
    };
  } catch {
    // 统计失败不影响列表
  }
}

async function triggerFetch() {
  fetching.value = true;
  try {
    const { data } = await ApiService.post("/rss/fetch", {});
    ElMessage.success(typeof data === "string" ? data : "抓取完成");
    await Promise.all([load(1), loadStats(), loadSources()]);
  } catch {
    ElMessage.error("抓取失败，请查看失败记录");
  } finally {
    fetching.value = false;
  }
}

onMounted(() => {
  loadSources();
  loadStats();
  load(1);
});
</script>

<style scoped>
.fetch-pager {
  padding: 0 16px 16px;
}

.kc-error-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.kc-error-cell__text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--el-color-danger);
}

.kc-error-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
  font-family: inherit;
}
</style>
