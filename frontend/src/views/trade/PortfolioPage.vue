<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--stats">
      <KcStat
        label="持仓市值"
        :icon="PieChart"
        tone="violet"
        :loading="loading"
        :value="formatMoney(marketValue)"
      />
      <KcStat
        label="浮动盈亏"
        :icon="TrendCharts"
        tone="rise"
        :loading="loading"
      >
        <KcChange :value="positions.length ? pnl : null" />
        <template #hint>
          收益率 <KcChange :value="pnlPercent" percent />
        </template>
      </KcStat>
      <KcStat
        label="可用资金"
        :icon="Wallet"
        tone="info"
        :loading="loading"
        :value="formatMoney(asset?.accountBalance)"
      />
      <KcStat
        label="累计成交"
        :icon="Tickets"
        tone="warning"
        :loading="loading"
        :value="`${trades.length} 笔`"
        :hint="`挂单中 ${activeOrders.length} 笔`"
      />
    </div>

    <KcPanel flush>
      <template #title>
        <el-segmented v-model="tab" :options="tabs" />
      </template>
      <template #actions>
        <template v-if="tab === 'positions'">
          <el-button
            :icon="Download"
            :disabled="!positions.length"
            @click="exportPositionFile"
            >导出</el-button
          >
        </template>
        <template v-else-if="tab === 'orders'">
          <el-checkbox v-model="onlyActive">只看挂单中</el-checkbox>
        </template>
        <template v-else>
          <el-input
            v-model="tradeKeyword"
            :prefix-icon="Search"
            placeholder="按股票代码筛选"
            clearable
            class="kc-toolbar__search"
          />
          <el-button
            :icon="Download"
            :disabled="!selectedTrades.length"
            @click="exportTradeFile"
            >导出所选（{{ selectedTrades.length }}）</el-button
          >
        </template>
        <el-button :icon="Refresh" circle :loading="loading" @click="load" />
      </template>

      <!-- 持仓 -->
      <el-table
        v-if="tab === 'positions'"
        v-loading="loading"
        :data="positions"
        empty-text="还没有持仓"
      >
        <el-table-column label="股票" min-width="150" fixed>
          <template #default="{ row }">
            <router-link
              :to="`/trade?code=${row.symbol}`"
              class="kc-stock-cell"
            >
              <strong>{{ quotes.nameOf(row.symbol) || row.symbol }}</strong>
              <span>{{ row.symbol }}</span>
            </router-link>
          </template>
        </el-table-column>
        <el-table-column label="持有数量" min-width="100" align="right">
          <template #default="{ row }"
            ><span class="kc-num">{{ row.quantity }}</span></template
          >
        </el-table-column>
        <el-table-column label="成本价" min-width="100" align="right">
          <template #default="{ row }"
            ><span class="kc-num">{{
              formatNumber(row.entryPrice)
            }}</span></template
          >
        </el-table-column>
        <el-table-column label="最新价" min-width="100" align="right">
          <template #default="{ row }"
            ><span class="kc-num">{{
              formatNumber(quotes.priceOf(row.symbol))
            }}</span></template
          >
        </el-table-column>
        <el-table-column label="市值" min-width="120" align="right">
          <template #default="{ row }"
            ><span class="kc-num">{{
              formatMoney(valueOf(row))
            }}</span></template
          >
        </el-table-column>
        <el-table-column label="浮动盈亏" min-width="130" align="right">
          <template #default="{ row }">
            <div class="pnl-cell">
              <KcChange :value="valueOf(row) - costOf(row)" />
              <KcChange :value="pnlPercentOf(row)" percent />
            </div>
          </template>
        </el-table-column>
        <el-table-column label="建仓时间" min-width="150">
          <template #default="{ row }">{{
            formatDateTime(row.entryTime)
          }}</template>
        </el-table-column>
        <el-table-column label="操作" width="130" align="right" fixed="right">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              @click="router.push(`/trade?code=${row.symbol}`)"
              >交易</el-button
            >
            <el-button link type="danger" @click="sellAll(row)">清仓</el-button>
          </template>
        </el-table-column>
      </el-table>

      <!-- 挂单 -->
      <el-table
        v-else-if="tab === 'orders'"
        v-loading="loading"
        :data="shownOrders"
        empty-text="没有挂单"
      >
        <el-table-column label="股票" min-width="150">
          <template #default="{ row }">
            <router-link
              :to="`/trade?code=${row.stockNumber}`"
              class="kc-stock-cell"
            >
              <strong>{{
                quotes.nameOf(row.stockNumber) || row.stockNumber
              }}</strong>
              <span>{{ row.stockNumber }}</span>
            </router-link>
          </template>
        </el-table-column>
        <el-table-column label="方向" width="90">
          <template #default="{ row }">
            <el-tag
              size="small"
              :type="row.side === 'buy' ? 'danger' : 'success'"
              >{{ row.side === "buy" ? "买入" : "卖出" }}</el-tag
            >
          </template>
        </el-table-column>
        <el-table-column label="限价" min-width="100" align="right">
          <template #default="{ row }"
            ><span class="kc-num">{{
              formatNumber(row.limitPrice)
            }}</span></template
          >
        </el-table-column>
        <el-table-column label="数量" min-width="90" align="right">
          <template #default="{ row }"
            ><span class="kc-num">{{ row.quantity }}</span></template
          >
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag
              size="small"
              :type="row.status === 'pending' ? 'warning' : 'info'"
              effect="plain"
              >{{ orderStatusLabel(row.status) }}</el-tag
            >
          </template>
        </el-table-column>
        <el-table-column label="创建时间" min-width="160">
          <template #default="{ row }">{{
            formatDateTime(row.createTime)
          }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90" align="right">
          <template #default="{ row }">
            <el-button
              v-if="row.status === 'pending'"
              link
              type="danger"
              @click="cancelOrder(row)"
              >撤单</el-button
            >
          </template>
        </el-table-column>
      </el-table>

      <!-- 成交记录 -->
      <template v-else>
        <el-table
          v-loading="loading"
          :data="pagedTrades"
          row-key="tradeId"
          empty-text="没有成交记录"
          @selection-change="onTradeSelect"
        >
          <el-table-column type="selection" width="44" reserve-selection />
          <el-table-column label="成交时间" min-width="160">
            <template #default="{ row }">{{
              formatDateTime(row.tradeTime)
            }}</template>
          </el-table-column>
          <el-table-column label="股票" min-width="140">
            <template #default="{ row }">
              <router-link
                :to="`/trade?code=${row.symbol}`"
                class="kc-stock-cell"
              >
                <strong>{{ quotes.nameOf(row.symbol) || row.symbol }}</strong>
                <span>{{ row.symbol }}</span>
              </router-link>
            </template>
          </el-table-column>
          <el-table-column label="方向" width="80">
            <template #default="{ row }">
              <el-tag
                size="small"
                :type="isBuy(row.tradeType) ? 'danger' : 'success'"
                >{{ isBuy(row.tradeType) ? "买入" : "卖出" }}</el-tag
              >
            </template>
          </el-table-column>
          <el-table-column label="委托" width="80">
            <template #default="{ row }">{{
              orderTypeLabel(row.orderType)
            }}</template>
          </el-table-column>
          <el-table-column label="数量" min-width="80" align="right">
            <template #default="{ row }"
              ><span class="kc-num">{{ row.quantity }}</span></template
            >
          </el-table-column>
          <el-table-column label="成交价" min-width="90" align="right">
            <template #default="{ row }"
              ><span class="kc-num">{{
                formatNumber(row.price)
              }}</span></template
            >
          </el-table-column>
          <el-table-column label="成交额" min-width="120" align="right">
            <template #default="{ row }">
              <span class="kc-num">{{
                formatMoney(row.totalValue ?? row.price * row.quantity)
              }}</span>
            </template>
          </el-table-column>
        </el-table>
        <div class="kc-pagination portfolio-pager">
          <el-pagination
            v-model:current-page="tradePage"
            layout="total, prev, pager, next"
            :page-size="TRADE_PAGE_SIZE"
            :total="filteredTrades.length"
            hide-on-single-page
          />
        </div>
      </template>
    </KcPanel>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  Download,
  PieChart,
  Refresh,
  Search,
  Tickets,
  TrendCharts,
  Wallet,
} from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcStat from "@/components/ui/KcStat.vue";
import KcChange from "@/components/ui/KcChange.vue";
import JwtService from "@/core/services/JwtService";
import { useQuotes } from "@/composables/useQuotes";
import { saveBlob } from "@/core/helpers/download";
import {
  cancelPendingOrder,
  exportPositions,
  exportTrades,
  getAssets,
  getPendingOrders,
  getPositions,
  getTrades,
  placeMarketOrder,
  type PendingOrder,
  type Position,
  type TradeRecord,
  type UserAsset,
} from "@/api/trading";
import {
  formatDateTime,
  formatMoney,
  formatNumber,
} from "@/core/helpers/format";

const TRADE_PAGE_SIZE = 15;
type Tab = "positions" | "orders" | "trades";

const route = useRoute();
const router = useRouter();
const quotes = useQuotes();
const userId = JwtService.getUserId() ?? "";

const tabs = [
  { label: "持仓", value: "positions" },
  { label: "订单", value: "orders" },
  { label: "成交记录", value: "trades" },
];
const tab = ref<Tab>(
  (["positions", "orders", "trades"].includes(route.query.tab as string)
    ? route.query.tab
    : "positions") as Tab
);
watch(tab, (t) => router.replace({ query: { ...route.query, tab: t } }));

const loading = ref(true);
const asset = ref<UserAsset | null>(null);
const positions = ref<Position[]>([]);
const orders = ref<PendingOrder[]>([]);
const trades = ref<TradeRecord[]>([]);

// ---------- 持仓 ----------

const priceOf = (p: Position) => quotes.priceOf(p.symbol) ?? p.entryPrice;
const valueOf = (p: Position) => Number(p.quantity) * Number(priceOf(p));
const costOf = (p: Position) => Number(p.quantity) * Number(p.entryPrice);
const pnlPercentOf = (p: Position) => {
  const c = costOf(p);
  return c ? ((valueOf(p) - c) / c) * 100 : null;
};
const marketValue = computed(() =>
  positions.value.reduce((s, p) => s + valueOf(p), 0)
);
const totalCost = computed(() =>
  positions.value.reduce((s, p) => s + costOf(p), 0)
);
const pnl = computed(() => marketValue.value - totalCost.value);
const pnlPercent = computed(() =>
  totalCost.value ? (pnl.value / totalCost.value) * 100 : null
);

async function sellAll(p: Position) {
  const name = quotes.nameOf(p.symbol) || p.symbol;
  const ok = await ElMessageBox.confirm(
    `按市价卖出全部 ${p.quantity} 股「${name}」？`,
    "清仓",
    { type: "warning", confirmButtonText: "卖出", cancelButtonText: "取消" }
  ).catch(() => false);
  if (!ok) return;
  try {
    await placeMarketOrder({
      userId,
      symbol: p.symbol,
      side: "sell",
      quantity: Number(p.quantity),
    });
    ElMessage.success(`已卖出 ${name}`);
    await load();
  } catch {
    ElMessage.error("卖出失败，请稍后再试");
  }
}

async function exportPositionFile() {
  try {
    saveBlob(await exportPositions(userId), `positions_${userId}.txt`);
  } catch {
    ElMessage.error("导出失败");
  }
}

// ---------- 订单 ----------

const onlyActive = ref(false);
const activeOrders = computed(() =>
  orders.value.filter((o) => o.status === "pending")
);
const shownOrders = computed(() =>
  [...(onlyActive.value ? activeOrders.value : orders.value)].sort((a, b) =>
    (b.createTime ?? "").localeCompare(a.createTime ?? "")
  )
);
const orderStatusLabel = (s: string) =>
  ({ pending: "挂单中", executed: "已成交", cancelled: "已撤销" }[s] ?? s);

async function cancelOrder(o: PendingOrder) {
  const ok = await ElMessageBox.confirm("撤销这笔挂单？", "撤单", {
    type: "warning",
    confirmButtonText: "撤单",
    cancelButtonText: "取消",
  }).catch(() => false);
  if (!ok) return;
  try {
    await cancelPendingOrder(o.pendingOrderId);
    orders.value = orders.value.filter(
      (x) => x.pendingOrderId !== o.pendingOrderId
    );
    ElMessage.success("已撤单");
  } catch {
    ElMessage.error("撤单失败");
  }
}

// ---------- 成交 ----------

const tradeKeyword = ref("");
const tradePage = ref(1);
const selectedTrades = ref<TradeRecord[]>([]);
const filteredTrades = computed(() => {
  const k = tradeKeyword.value.trim().toLowerCase();
  return [...trades.value]
    .filter((t) => !k || t.symbol.toLowerCase().includes(k))
    .sort((a, b) => (b.tradeTime ?? "").localeCompare(a.tradeTime ?? ""));
});
const pagedTrades = computed(() =>
  filteredTrades.value.slice(
    (tradePage.value - 1) * TRADE_PAGE_SIZE,
    tradePage.value * TRADE_PAGE_SIZE
  )
);
watch(tradeKeyword, () => (tradePage.value = 1));

const onTradeSelect = (rows: TradeRecord[]) => (selectedTrades.value = rows);

const isBuy = (t?: string) => (t ?? "").toLowerCase().includes("buy");
const orderTypeLabel = (t?: string) =>
  ({ market: "市价", limit: "限价" }[(t ?? "").toLowerCase()] ?? (t || "—"));

async function exportTradeFile() {
  try {
    saveBlob(
      await exportTrades(selectedTrades.value.map((t) => t.tradeId)),
      "trade_records.txt"
    );
  } catch {
    ElMessage.error("导出失败");
  }
}

// ---------- 加载 ----------

async function load() {
  loading.value = true;
  const [a, p, o, t] = await Promise.all([
    getAssets(userId).catch(() => null),
    getPositions(userId).catch(() => []),
    getPendingOrders(userId).catch(() => []),
    getTrades(userId).catch(() => []),
  ]);
  asset.value = a;
  positions.value = p;
  orders.value = o;
  trades.value = t;
  loading.value = false;
  await quotes.refresh(p.map((x) => x.symbol));
  await quotes.refresh(
    [...o.map((x) => x.stockNumber), ...t.map((x) => x.symbol)],
    false
  );
}

onMounted(load);
</script>

<style scoped lang="scss">
.pnl-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  font-size: 13px;
}

.portfolio-pager {
  padding: 0 16px 16px;
}
</style>
