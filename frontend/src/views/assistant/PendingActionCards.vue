<template>
  <section
    v-if="items.length || error"
    class="pending-actions"
    aria-label="待确认操作"
  >
    <h3>最近20条操作</h3>
    <p v-if="error" role="alert">
      {{ error }} <button type="button" @click="load">重试加载</button>
    </p>
    <article v-for="item in items" :key="item.id" class="pending-action">
      <h3>
        {{ labels[item.actionType] || "待确认操作" }} · {{ item.stockName }}
        {{ item.stockNumber }}
      </h3>
      <p>
        创建于
        {{
          new Date(item.createdAt).toLocaleString("zh-CN", { hour12: false })
        }}
      </p>
      <p v-if="item.quantity != null">
        {{ item.side === "buy" ? "买入" : "卖出" }} {{ item.quantity }} 股
        <template v-if="item.actionType === 'place_order'">
          ·
          {{
            item.orderType === "limit" ? `限价 ${item.limitPrice} 元` : "市价"
          }}</template
        >
      </p>
      <p v-if="item.targetOrderId">
        挂单编号：{{ item.targetOrderId }}，原限价 {{ item.limitPrice }} 元
      </p>
      <p v-if="item.latestPrice != null">
        当前报价：{{ item.latestPrice }} 元/股<span v-if="item.latestPriceTime"
          >（{{ item.latestPriceTime.replace("T", " ") }} 北京时间）</span
        >
      </p>
      <p v-if="item.estimatedAmount != null">
        预估金额：{{ item.estimatedAmount }} 元，以确认时实际结果为准
      </p>
      <p v-if="item.referencePrice != null">
        创建参考价：{{ item.referencePrice }} 元；确认时偏离超过 1% 会作废
      </p>
      <p v-if="item.status === 'pending'">
        {{
          remaining(item) > 0
            ? `剩余 ${Math.ceil(remaining(item) / 1000)} 秒`
            : "已过期，请重新发起"
        }}
      </p>
      <p v-else role="status">
        {{ statuses[item.status] || item.status
        }}{{
          item.errorCode ? `：${errors[item.errorCode] || item.errorCode}` : ""
        }}
      </p>
      <p v-if="item.executedAmount != null">
        成交金额：{{ item.executedAmount }} 元，成交价：{{ item.executedPrice }}
        元
      </p>
      <p v-if="item.createdOrderId">已生成挂单：{{ item.createdOrderId }}</p>
      <p v-if="item.status === 'pending'">
        请核对以上内容。只有点击确认才会执行；限价买单会冻结资金。
      </p>
      <div v-if="item.status === 'pending'" class="pending-action__buttons">
        <el-button
          type="primary"
          :loading="busy === item.id"
          :disabled="!!busy || remaining(item) <= 0"
          @click="act(item, true)"
          >确认执行</el-button
        >
        <el-button
          :disabled="!!busy || remaining(item) <= 0"
          @click="act(item, false)"
          >拒绝</el-button
        >
      </div>
    </article>
  </section>
</template>
<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import {
  listPendingActions,
  getPendingAction,
  confirmPendingAction,
  rejectPendingAction,
  type PendingAction,
} from "@/api/pendingActions";
const props = defineProps<{ refresh: number }>();
const items = ref<PendingAction[]>([]);
const error = ref("");
const busy = ref("");
const elapsed = ref(performance.now());
const clocks = new Map<string, { server: number; received: number }>();
let disposed = false;
let generation = 0;
let reloadAfterAction = false;
const timer = window.setInterval(() => {
  elapsed.value = performance.now();
}, 250);
onBeforeUnmount(() => {
  disposed = true;
  generation++;
  window.clearInterval(timer);
});
const labels: Record<string, string> = {
  place_order: "下单",
  cancel_order: "撤单",
  add_to_watchlist: "加入自选",
  remove_from_watchlist: "移出自选",
};
const statuses: Record<string, string> = {
  executed: "已执行",
  rejected: "已拒绝",
  expired: "已过期，请重新发起",
  price_changed: "价格变化超过1%，请重新发起",
  failed: "执行失败",
};
const errors: Record<string, string> = {
  insufficient_balance: "可用余额不足",
  insufficient_position: "持仓不足",
  quote_not_found: "暂时没有报价",
  pending_action_expired: "操作已过期",
  pending_action_not_pending: "操作已处理",
  args_hash_mismatch: "操作参数不匹配，请重新加载",
  agent_writes_disabled: "写操作暂未开放",
};
function remember(item: PendingAction) {
  clocks.set(item.id, {
    server: Date.parse(item.serverTime),
    received: performance.now(),
  });
  return item;
}
function remaining(item: PendingAction) {
  const clock = clocks.get(item.id);
  return clock
    ? Date.parse(item.expiresAt) -
        clock.server -
        (elapsed.value - clock.received)
    : 0;
}
async function load() {
  if (busy.value) {
    reloadAfterAction = true;
    return;
  }
  const current = ++generation;
  try {
    const pending = await listPendingActions();
    if (disposed || current !== generation) return;
    const pendingIds = new Set(pending.map((item) => item.id));
    const terminal = items.value.filter(
      (item) => item.status !== "pending" && !pendingIds.has(item.id)
    );
    items.value = [...pending.map(remember), ...terminal].slice(0, 20);
    const visibleIds = new Set(items.value.map((item) => item.id));
    for (const id of clocks.keys()) {
      if (!visibleIds.has(id)) clocks.delete(id);
    }
    error.value = "";
  } catch {
    if (!disposed && current === generation)
      error.value = "暂时无法读取待确认操作，请稍后重试。";
  }
}
async function act(item: PendingAction, confirm: boolean) {
  if (busy.value || remaining(item) <= 0) return;
  generation++; // 丢弃动作开始前发出的旧pending快照，不能复活按钮。
  busy.value = item.id;
  try {
    const result = confirm
      ? await confirmPendingAction(item)
      : await rejectPendingAction(item.id);
    if (!disposed)
      items.value = items.value.map((old) =>
        old.id === result.id ? remember(result) : old
      );
    error.value = "";
  } catch {
    if (!disposed) {
      error.value = "暂时无法确认本次响应，请以卡片的最新状态为准。";
      try {
        const latest = await getPendingAction(item.id);
        if (!disposed)
          items.value = items.value.map((old) =>
            old.id === latest.id ? remember(latest) : old
          );
      } catch {
        /* 保留卡片供重试，不自动执行 */
      }
    }
  } finally {
    busy.value = "";
    if (reloadAfterAction && !disposed) {
      reloadAfterAction = false;
      void load();
    }
  }
}
watch(() => props.refresh, load, { immediate: true });
</script>
<style scoped>
.pending-actions {
  flex-shrink: 0;
  max-height: 45%;
  overflow: auto;
  border-top: 1px solid var(--kc-border);
  padding: 12px 20px;
}
.pending-action {
  border: 1px solid var(--kc-border);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 8px;
}
.pending-action h3 {
  font-size: 14px;
  margin: 0 0 6px;
}
.pending-action p {
  font-size: 13px;
  margin: 4px 0;
}
.pending-action__buttons {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}
</style>
