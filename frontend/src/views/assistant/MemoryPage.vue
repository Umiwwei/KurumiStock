<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--main-side">
      <KcPanel
        flush
        title="小祥记住的内容"
        :subtitle="
          !settings
            ? ''
            : !settings.enabled
            ? '记忆已关闭：不会记新的内容，回答时也不会用到下面这些'
            : '回答时会参考这些内容；不对的可以直接删掉'
        "
      >
        <template #actions>
          <el-button :icon="Refresh" :loading="loading" @click="load"
            >刷新</el-button
          >
          <el-button
            type="danger"
            plain
            :icon="Delete"
            :disabled="!items.length"
            @click="clearAll"
            >清空全部</el-button
          >
        </template>

        <div v-loading="loading" class="memory-list">
          <el-result
            v-if="loadFailed && !loading"
            icon="warning"
            title="记忆加载失败"
            sub-title="稍后点「刷新」再试，对话不受影响"
          />
          <el-empty
            v-else-if="!loading && !items.length"
            :description="
              settings?.noticeAcknowledgedAt
                ? '还没有记住任何内容'
                : '还没有记住任何内容：在 AI 助手页面确认记忆说明之后才会开始记'
            "
            :image-size="80"
          />
          <template v-for="group in groups" :key="group.title">
            <div v-if="group.items.length" class="memory-list__heading">
              {{ group.title }} · {{ group.items.length }}
            </div>
            <div v-for="m in group.items" :key="m.id" class="memory">
              <div class="memory__main">
                <div class="memory__label">{{ memoryLabel(m) }}</div>
                <p class="memory__content">{{ m.content }}</p>
                <div class="memory__meta">
                  <el-tag
                    size="small"
                    :type="m.source === 'user_explicit' ? 'success' : 'info'"
                    effect="plain"
                    disable-transitions
                    >{{ SOURCE_LABELS[m.source] ?? m.source }}</el-tag
                  >
                  <span>更新于 {{ formatDateTime(m.updatedAt) }}</span>
                </div>
              </div>
              <el-button
                :icon="Delete"
                text
                circle
                :aria-label="`删除记忆「${m.content}」`"
                @click="remove(m)"
              />
            </div>
          </template>
        </div>
      </KcPanel>

      <div class="memory-side">
        <KcPanel title="记忆开关">
          <!-- 设置拿到之前不显示开关，免得先画成「开启」再跳成「关闭」 -->
          <div v-if="settings" class="memory-switch">
            <el-switch
              :model-value="settings.enabled"
              :loading="switching"
              active-text="开启"
              inactive-text="关闭"
              @change="onToggle"
            />
          </div>
          <p v-if="!settings" class="memory-side__text">
            {{
              loading ? "正在读取设置…" : "设置读取失败，稍后点「刷新」再试。"
            }}
          </p>
          <p v-else class="memory-side__text">
            {{
              !settings.enabled
                ? "已关闭：小祥不会记新的内容，回答时也不会用到已有的记忆。"
                : settings?.noticeAcknowledgedAt
                ? `已开启：小祥会在每轮回答之后记下值得记的内容。你在 ${formatDateTime(
                    settings.noticeAcknowledgedAt
                  )} 确认过记忆说明。`
                : "已开启，但你还没有确认记忆说明，所以小祥现在什么都不会记。"
            }}
          </p>
          <el-button
            v-if="settings?.enabled && !settings.noticeAcknowledgedAt"
            type="primary"
            :loading="acknowledging"
            @click="acknowledge"
            >我已了解，开始记忆</el-button
          >
        </KcPanel>

        <KcPanel title="记什么、不记什么">
          <MemoryScope />
          <p class="memory-side__text memory-side__note">
            记忆和对话分开保存：刷新页面、开新对话后小祥仍然记得。事实最多保留
            30 条，满了先去掉最久没有更新的；删除是永久删除。
          </p>
        </KcPanel>
      </div>
    </div>

    <el-dialog
      v-model="disableOpen"
      title="关闭记忆"
      width="min(480px, 92vw)"
      :close-on-click-modal="!switching"
    >
      <p class="memory-side__text">
        关闭后小祥不会再记新的内容，回答时也不会用到已有的记忆。已有的记忆怎么处理？
      </p>
      <el-radio-group v-model="disableMode" class="memory-disable">
        <el-radio value="keep">保留已有记忆（以后重新开启还能用）</el-radio>
        <el-radio value="delete"
          >同时删除全部记忆（{{ items.length }} 条，不能恢复）</el-radio
        >
      </el-radio-group>
      <template #footer>
        <el-button :disabled="switching" @click="disableOpen = false"
          >取消</el-button
        >
        <el-button
          :type="disableMode === 'delete' ? 'danger' : 'primary'"
          :loading="switching"
          @click="confirmDisable"
          >关闭记忆</el-button
        >
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Delete, Refresh } from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import MemoryScope from "@/views/assistant/MemoryScope.vue";
import {
  acknowledgeMemoryNotice,
  deleteAllMemories,
  deleteMemory,
  getMemorySettings,
  listMemories,
  memoryLabel,
  SOURCE_LABELS,
  updateMemorySettings,
  type MemoryItem,
  type MemorySettings,
} from "@/api/memory";
import { formatDateTime } from "@/core/helpers/format";

const items = ref<MemoryItem[]>([]);
const settings = ref<MemorySettings | null>(null);
const loading = ref(true);
const loadFailed = ref(false);

// 接口已经按「画像在前，其余按更新时间倒序」排好，这里只分组
const groups = computed(() => [
  {
    title: "画像",
    items: items.value.filter((m) => m.kind === "profile"),
  },
  { title: "事实", items: items.value.filter((m) => m.kind === "fact") },
]);

async function load() {
  loading.value = true;
  loadFailed.value = false;
  // 列表和设置分开处理：一个接口失败不连累另一个
  const [list, s] = await Promise.allSettled([
    listMemories(),
    getMemorySettings(),
  ]);
  if (list.status === "fulfilled") {
    items.value = list.value.items;
  } else {
    // 不留上一次的列表：删除不能恢复，不能让人对着过期的内容删
    items.value = [];
    loadFailed.value = true;
  }
  if (s.status === "fulfilled") settings.value = s.value;
  loading.value = false;
}

async function remove(m: MemoryItem) {
  const ok = await ElMessageBox.confirm(
    `删除「${m.content}」？删除后不能恢复。`,
    "删除记忆",
    { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
  ).catch(() => false);
  if (!ok) return;
  try {
    await deleteMemory(m.id);
    items.value = items.value.filter((x) => x.id !== m.id);
    ElMessage.success("已删除");
  } catch (err) {
    // 404：已经被删掉了（例如在另一个标签页），列表里去掉即可
    if ((err as { response?: { status?: number } }).response?.status === 404) {
      items.value = items.value.filter((x) => x.id !== m.id);
      ElMessage.success("已删除");
      return;
    }
    ElMessage.error("删除失败");
  }
}

async function clearAll() {
  const ok = await ElMessageBox.confirm(
    `删除全部 ${items.value.length} 条记忆？删除后不能恢复，记忆开关不变。`,
    "清空全部记忆",
    { type: "warning", confirmButtonText: "全部删除", cancelButtonText: "取消" }
  ).catch(() => false);
  if (!ok) return;
  try {
    await deleteAllMemories();
    items.value = [];
    ElMessage.success("已全部删除");
  } catch {
    ElMessage.error("删除失败");
  }
}

// ---------- 开关 ----------

const switching = ref(false);
const disableOpen = ref(false);
const disableMode = ref<"keep" | "delete">("keep");

async function onToggle(value: string | number | boolean) {
  if (value) {
    switching.value = true;
    try {
      settings.value = await updateMemorySettings(true);
      ElMessage.success("记忆已开启");
    } catch {
      ElMessage.error("开启失败");
    } finally {
      switching.value = false;
    }
    return;
  }
  // 关闭要先选「保留」还是「同时删除」（D4），确认之前开关保持原样
  disableMode.value = "keep";
  disableOpen.value = true;
}

async function confirmDisable() {
  const deleteAll = disableMode.value === "delete";
  switching.value = true;
  try {
    settings.value = await updateMemorySettings(false, deleteAll);
    if (deleteAll) items.value = [];
    disableOpen.value = false;
    ElMessage.success(deleteAll ? "记忆已关闭，已删除全部记忆" : "记忆已关闭");
  } catch {
    ElMessage.error("关闭失败");
  } finally {
    switching.value = false;
  }
}

const acknowledging = ref(false);
async function acknowledge() {
  acknowledging.value = true;
  try {
    settings.value = await acknowledgeMemoryNotice();
  } catch {
    ElMessage.error("保存失败，请重试");
  } finally {
    acknowledging.value = false;
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
.memory-list {
  min-height: 160px;

  &__heading {
    padding: 12px 20px 6px;
    font-size: 12px;
    font-weight: 600;
    color: var(--kc-text-muted);
  }
}

.memory {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 20px;
  border-top: 1px solid var(--kc-border);

  &__main {
    flex: 1;
    min-width: 0;
  }

  &__label {
    font-size: 12px;
    color: var(--kc-text-muted);
  }

  &__content {
    margin: 2px 0 6px;
    overflow-wrap: anywhere;
  }

  &__meta {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    font-size: 12px;
    color: var(--kc-text-faint);
  }
}

.memory-side {
  display: flex;
  flex-direction: column;
  gap: var(--kc-gap);

  &__text {
    margin: 10px 0;
    font-size: 13px;
    color: var(--kc-text-muted);
    line-height: 1.7;
  }

  &__note {
    margin-bottom: 0;
  }
}

.memory-disable {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}
</style>
