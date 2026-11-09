<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--stats">
      <KcStat
        label="未读通知"
        :icon="BellFilled"
        tone="warning"
        :value="unread"
        :loading="loading && !items.length"
        hint="新通知实时推送，断线时每 60 秒兜底刷新"
      />
      <KcStat
        label="已加载"
        :icon="Tickets"
        tone="info"
        :value="items.length"
        :loading="loading && !items.length"
        :hint="filter === 'unread' ? '当前筛选：未读' : '当前筛选：全部'"
      />
    </div>

    <KcPanel flush>
      <template #title>
        <el-segmented v-model="filter" :options="filters" />
      </template>
      <template #actions>
        <el-button :icon="Refresh" :loading="loading" @click="reload"
          >刷新</el-button
        >
        <el-button
          type="primary"
          plain
          :icon="CircleCheck"
          :disabled="unread === 0"
          :loading="markingAll"
          @click="markAll"
          >全部已读</el-button
        >
      </template>

      <div v-loading="loading" class="notify-list">
        <el-empty
          v-if="!loading && !items.length"
          class="notify-list__empty"
          :description="emptyText"
          :image-size="80"
        />

        <button
          v-for="n in items"
          :key="n.notificationId"
          type="button"
          class="notify"
          :class="{ 'is-unread': !n.isRead }"
          @click="openNotification(n)"
        >
          <span class="notify__icon" :class="`notify__icon--${metaOf(n).tone}`">
            <el-icon :size="18"><component :is="metaOf(n).icon" /></el-icon>
          </span>
          <span class="notify__body">
            <span class="notify__head">
              <strong class="notify__title">{{ n.title }}</strong>
              <span class="notify__time kc-faint">
                {{ metaOf(n).label }} ·
                {{ formatDateTime(n.createTime) }}
              </span>
            </span>
            <span class="notify__content">{{ n.content }}</span>
          </span>
          <span v-if="!n.isRead" class="notify__dot" aria-hidden="true" />
          <span class="kc-sr-only">{{ n.isRead ? "已读" : "未读" }}</span>
        </button>

        <div v-if="items.length" class="notify-list__more">
          <el-button v-if="hasMore" :loading="loadingMore" @click="loadMore"
            >加载更多</el-button
          >
          <span v-else class="kc-faint">没有更多了</span>
        </div>
      </div>
    </KcPanel>
  </div>
</template>

<script setup lang="ts">
import {
  computed,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
  type Component,
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  Bell,
  BellFilled,
  CircleCheck,
  CircleCheckFilled,
  CircleCloseFilled,
  Refresh,
  Tickets,
} from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcStat from "@/components/ui/KcStat.vue";
import {
  listNotifications,
  markAllRead,
  markRead,
  type NotificationDto,
} from "@/api/notifications";
import {
  onNotificationPushed,
  useNotificationUnread,
} from "@/composables/useNotificationUnread";
import { formatDateTime } from "@/core/helpers/format";

const LIMIT = 20;

const filter = ref<"all" | "unread">("all");
const filters: { label: string; value: "all" | "unread" }[] = [
  { label: "全部", value: "all" },
  { label: "未读", value: "unread" },
];

const items = ref<NotificationDto[]>([]);
const loading = ref(false);
const loadingMore = ref(false);
const markingAll = ref(false);
const hasMore = ref(false);

// 顶栏角标和页面共用同一份未读数；标记已读后 refresh() 让角标立刻更新
const { unread, refresh: refreshUnread } = useNotificationUnread();

/** 取消实时推送订阅；页面卸载时调用 */
let unsubscribePush: (() => void) | undefined;

/** 「全部」不传 unread 参数，「未读」传 true */
const unreadParam = computed(() =>
  filter.value === "unread" ? true : undefined
);
const emptyText = computed(() =>
  filter.value === "unread" ? "没有未读通知" : "还没有通知"
);

interface NotifyMeta {
  label: string;
  icon: Component;
  tone: "brand" | "neutral";
}

const TYPE_META: Record<string, NotifyMeta> = {
  ORDER_FILLED: { label: "成交", icon: CircleCheckFilled, tone: "brand" },
  ORDER_CANCELLED: { label: "撤单", icon: CircleCloseFilled, tone: "neutral" },
};

// 以后后端加新类型时，用默认样式照常显示，不让列表崩掉
const metaOf = (n: NotificationDto): NotifyMeta =>
  TYPE_META[n.type] ?? { label: "通知", icon: Bell, tone: "neutral" };

/** 第一页：首次进入、刷新、切换筛选都走这里 */
let listVersion = 0;
async function loadFirstPage() {
  const version = ++listVersion;
  loading.value = true;
  try {
    const page = await listNotifications(
      LIMIT,
      undefined,
      unreadParam.value
    );
    // 连续切换筛选/刷新时只认最新一次请求的结果
    if (version !== listVersion) return;
    items.value = page;
    hasMore.value = page.length === LIMIT;
  } catch {
    if (version === listVersion) ElMessage.error("加载通知失败");
  } finally {
    if (version === listVersion) loading.value = false;
  }
}

/** 用上一页最后一条的 notificationId 作为 before 继续取 */
async function loadMore() {
  const last = items.value[items.value.length - 1];
  if (!last || loadingMore.value) return;
  const showing = filter.value;
  // 记录版本：请求期间如果触发了刷新/切换筛选，第一页会把列表整个换掉，这里的旧结果必须丢弃
  const version = listVersion;
  loadingMore.value = true;
  try {
    const page = await listNotifications(
      LIMIT,
      last.notificationId,
      unreadParam.value
    );
    if (version !== listVersion || showing !== filter.value) return;
    items.value = [...items.value, ...page];
    hasMore.value = page.length === LIMIT;
  } catch {
    if (version === listVersion && showing === filter.value) ElMessage.error("加载更多失败");
  } finally {
    loadingMore.value = false;
  }
}

async function reload() {
  await Promise.all([loadFirstPage(), refreshUnread()]);
}

async function openNotification(n: NotificationDto) {
  if (n.isRead) return;
  // 先就地标成已读，接口失败再改回来
  n.isRead = true;
  try {
    await markRead(n.notificationId);
    void refreshUnread();
  } catch {
    n.isRead = false;
    ElMessage.error("标记已读失败");
  }
}

async function markAll() {
  const ok = await ElMessageBox.confirm(
    "把所有未读通知标记为已读？",
    "全部已读",
    {
      type: "warning",
      confirmButtonText: "全部已读",
      cancelButtonText: "取消",
    }
  ).catch(() => false);
  if (!ok) return;
  markingAll.value = true;
  try {
    await markAllRead();
    ElMessage.success("已全部标记为已读");
    await reload();
  } catch {
    ElMessage.error("操作失败");
  } finally {
    markingAll.value = false;
  }
}

onMounted(() => {
  // 实时推送（ADR 0023）：新通知直接插到列表最前面，不用等下一次刷新；
  // 长连接由 useNotificationUnread() 统一维护（全页面一条），这里只订阅。
  unsubscribePush = onNotificationPushed((notification) => {
    if (filter.value === "unread" && notification.isRead) return;
    // 手动刷新可能已经把它取回来了，按 notificationId 去重
    if (
      items.value.some(
        (item) => item.notificationId === notification.notificationId
      )
    ) {
      return;
    }
    items.value = [notification, ...items.value];
  });
  void loadFirstPage();
});

onBeforeUnmount(() => {
  unsubscribePush?.();
});

// 切换筛选重新从第一页取
watch(filter, () => {
  loadingMore.value = false;
  void loadFirstPage();
});
</script>

<style scoped lang="scss">
.notify-list {
  min-height: 240px;
}

.notify-list__empty {
  padding: 36px 0;
}

.notify {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  width: 100%;
  padding: 16px 20px;
  border: none;
  border-bottom: 1px solid var(--kc-border);
  background: transparent;
  color: var(--kc-text);
  font: inherit;
  text-align: left;
  cursor: default;

  &:last-of-type {
    border-bottom: none;
  }

  &:hover {
    background: var(--kc-surface-hover);
  }

  &.is-unread {
    cursor: pointer;

    .notify__title {
      font-weight: 600;
    }
  }

  &__icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    width: 38px;
    height: 38px;
    border-radius: 10px;

    &--brand {
      color: var(--kc-brand);
      background: var(--kc-brand-soft);
    }

    &--neutral {
      color: var(--kc-text-muted);
      background: var(--kc-surface-hover);
    }
  }

  &__body {
    display: flex;
    flex-direction: column;
    gap: 4px;
    flex: 1;
    min-width: 0;
  }

  &__head {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }

  &__title {
    font-weight: 500;
    line-height: 1.4;
  }

  &__time {
    margin-left: auto;
    font-size: 12px;
    white-space: nowrap;
  }

  &__content {
    font-size: 13px;
    line-height: 1.6;
    color: var(--kc-text-muted);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  &__dot {
    flex-shrink: 0;
    width: 8px;
    height: 8px;
    margin-top: 7px;
    border-radius: 50%;
    background: var(--kc-brand);
  }
}

.notify-list__more {
  display: flex;
  justify-content: center;
  padding: 16px 20px;
  font-size: 12px;
}

@media (max-width: 767px) {
  .notify {
    gap: 10px;
    padding: 12px 16px;

    &__icon {
      width: 32px;
      height: 32px;
      border-radius: 8px;
    }

    &__time {
      width: 100%;
      margin-left: 0;
    }
  }
}
</style>
