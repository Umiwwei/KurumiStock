<template>
  <div class="kc-page">
    <!-- 行情头 -->
    <section class="quote">
      <div class="quote__id">
        <div class="quote__name">
          <h2>{{ info?.stockName || code }}</h2>
          <el-tag v-if="info?.exchangePlace" size="small" effect="plain">{{
            exchangeLabel(info.exchangePlace)
          }}</el-tag>
          <el-tag size="small" :type="marketOpen ? 'success' : 'info'">{{
            marketOpen ? "交易中" : "休市"
          }}</el-tag>
        </div>
        <span class="kc-faint"
          >{{ code }} · {{ quoteTimeText }} ·
          {{ quoteStream.statusText() }}</span
        >
      </div>

      <div class="quote__price">
        <span class="quote__last kc-num" :class="changeClass">{{
          formatNumber(lastPrice)
        }}</span>
        <div class="quote__delta">
          <KcChange :value="change" />
          <KcChange :value="changePercent" percent />
        </div>
      </div>

      <dl class="quote__facts">
        <div v-for="f in facts" :key="f.label">
          <dt>{{ f.label }}</dt>
          <dd class="kc-num">{{ f.value }}</dd>
        </div>
      </dl>

      <div class="quote__actions">
        <form class="quote__search" @submit.prevent="switchCode">
          <el-input
            v-model="codeInput"
            placeholder="股票代码"
            :prefix-icon="Search"
            maxlength="12"
          />
        </form>
        <el-button
          :type="inWatchlist ? 'default' : 'primary'"
          plain
          :icon="inWatchlist ? StarFilled : Star"
          :loading="watchBusy"
          @click="toggleWatch"
          >{{ inWatchlist ? "已自选" : "加自选" }}</el-button
        >
        <el-tooltip content="刷新行情">
          <el-button
            :icon="Refresh"
            circle
            :loading="loadingChart"
            @click="loadMarket"
          />
        </el-tooltip>
      </div>
    </section>

    <el-alert
      v-if="notFound"
      type="warning"
      show-icon
      :closable="false"
      :title="`没有找到 ${code} 的行情数据，请检查股票代码`"
    />

    <div class="kc-grid kc-grid--main-side trade-main">
      <!-- 图表 -->
      <KcPanel flush>
        <template #title>
          <el-segmented v-model="chartMode" :options="chartModes" />
        </template>
        <template #actions>
          <el-select
            v-if="chartMode !== 'intraday'"
            v-model="range"
            style="width: 120px"
            @change="loadDaily"
          >
            <el-option
              v-for="r in ranges"
              :key="r.value"
              :label="r.label"
              :value="r.value"
            />
          </el-select>
          <span v-else-if="!intradayIsToday && ticks.length" class="kc-faint"
            >今日暂无成交，显示最近一个交易日</span
          >
        </template>
        <div v-loading="loadingChart" class="trade-chart">
          <el-empty
            v-if="!loadingChart && !chartHasData"
            description="暂无数据"
            :image-size="80"
          />
          <KcChart
            v-else-if="chartMode === 'intraday'"
            type="area"
            :height="380"
            :series="intradaySeries"
            :options="intradayOptions"
          />
          <KcChart
            v-else-if="chartMode === 'kline'"
            type="candlestick"
            :height="380"
            :series="candleSeries"
            :options="candleOptions"
          />
          <KcChart
            v-else
            type="area"
            :height="380"
            :series="closeSeries"
            :options="closeOptions"
          />
        </div>
      </KcPanel>

      <!-- 下单 -->
      <div class="trade-side">
        <KcPanel title="下单">
          <el-segmented
            v-model="order.side"
            :options="sides"
            block
            class="ticket__side"
            :class="`ticket__side--${order.side}`"
          />
          <el-form
            label-position="top"
            class="ticket"
            novalidate
            @submit.prevent="submitOrder"
          >
            <el-form-item label="委托方式">
              <el-radio-group v-model="order.type">
                <el-radio-button value="market">市价</el-radio-button>
                <el-radio-button value="limit">限价</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item v-if="order.type === 'limit'" label="委托价格">
              <el-input-number
                v-model="order.price"
                :min="0.01"
                :step="0.01"
                :precision="2"
                controls-position="right"
                class="ticket__input"
              />
            </el-form-item>
            <el-form-item label="数量（股）">
              <el-input-number
                v-model="order.quantity"
                :min="1"
                :step="100"
                controls-position="right"
                class="ticket__input"
              />
              <div class="ticket__quick">
                <el-button
                  v-for="q in quickQuantities"
                  :key="q.label"
                  size="small"
                  :disabled="!q.value"
                  @click="order.quantity = q.value"
                  >{{ q.label }}</el-button
                >
              </div>
            </el-form-item>

            <dl class="ticket__summary">
              <div>
                <dt>预估金额</dt>
                <dd class="kc-num">{{ formatMoney(estimate) }}</dd>
              </div>
              <div>
                <dt>可用资金</dt>
                <dd class="kc-num">{{ formatMoney(asset?.accountBalance) }}</dd>
              </div>
              <div>
                <dt>持有</dt>
                <dd class="kc-num">{{ heldQuantity }} 股</dd>
              </div>
            </dl>

            <el-button
              native-type="submit"
              size="large"
              class="ticket__submit"
              :class="`ticket__submit--${order.side}`"
              :loading="submitting"
              >{{ submitLabel }}</el-button
            >
            <p class="ticket__note">
              {{
                order.type === "market"
                  ? "市价单按服务端最新行情成交"
                  : "限价单在价格满足时由后台撮合，可在「持仓与订单」撤单"
              }}
            </p>
          </el-form>
        </KcPanel>

        <KcPanel
          title="涨跌竞猜"
          subtitle="猜下一个交易日涨还是跌，次日来看结果"
        >
          <div class="guess">
            <p v-if="yesterday" class="guess__last">
              昨天你猜
              <b
                :class="yesterday.direction === 'up' ? 'kc-rise' : 'kc-fall'"
                >{{ yesterday.direction === "up" ? "涨" : "跌" }}</b
              >
              <template v-if="yesterdayCorrect != null">
                ，
                <el-tag
                  size="small"
                  :type="yesterdayCorrect ? 'success' : 'info'"
                  >{{ yesterdayCorrect ? "猜对了" : "没猜中" }}</el-tag
                >
              </template>
            </p>
            <p v-else class="guess__last kc-faint">昨天没有竞猜记录</p>
            <div class="guess__buttons">
              <el-button
                class="guess__up"
                :loading="guessing === 'up'"
                @click="guess('up')"
                >看涨</el-button
              >
              <el-button
                class="guess__down"
                :loading="guessing === 'down'"
                @click="guess('down')"
                >看跌</el-button
              >
            </div>
          </div>
        </KcPanel>
      </div>
    </div>

    <KcPanel v-if="myOrders.length" title="该股票的挂单" flush>
      <template #actions>
        <el-button
          text
          type="primary"
          @click="router.push('/portfolio?tab=orders')"
          >全部订单</el-button
        >
      </template>
      <el-table :data="myOrders">
        <el-table-column label="方向" width="80">
          <template #default="{ row }">
            <el-tag
              size="small"
              :type="row.side === 'buy' ? 'danger' : 'success'"
              >{{ row.side === "buy" ? "买入" : "卖出" }}</el-tag
            >
          </template>
        </el-table-column>
        <el-table-column label="限价" min-width="100">
          <template #default="{ row }">{{
            formatNumber(row.limitPrice)
          }}</template>
        </el-table-column>
        <el-table-column prop="quantity" label="数量" min-width="90" />
        <el-table-column label="创建时间" min-width="160">
          <template #default="{ row }">{{
            formatDateTime(row.createTime)
          }}</template>
        </el-table-column>
        <el-table-column label="" width="90" align="right">
          <template #default="{ row }">
            <el-button link type="danger" @click="cancelOrder(row)"
              >撤单</el-button
            >
          </template>
        </el-table-column>
      </el-table>
    </KcPanel>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { Refresh, Search, Star, StarFilled } from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcChart from "@/components/ui/KcChart.vue";
import KcChange from "@/components/ui/KcChange.vue";
import JwtService from "@/core/services/JwtService";
import { useQuoteStream } from "@/composables/useQuoteStream";
import type { QuoteUpdate } from "@/api/quote-stream.mjs";
import { useThemeStore } from "@/stores/theme";
import {
  addWatch,
  cancelPendingOrder,
  exchangeLabel,
  getAssets,
  getDailyBars,
  getIntraday,
  getPendingOrders,
  getPositions,
  getStockInfo,
  getWatchlist,
  getYesterdayPrediction,
  placeLimitOrder,
  placeMarketOrder,
  removeWatch,
  submitPrediction,
  type DailyBar,
  type PendingOrder,
  type Position,
  type Prediction,
  type RealTick,
  type StockInfo,
  type UserAsset,
} from "@/api/trading";
import {
  formatDateTime,
  formatMoney,
  formatNumber,
} from "@/core/helpers/format";

const DEFAULT_CODE = "000001";

const route = useRoute();
const theme = useThemeStore();
const router = useRouter();
const userId = JwtService.getUserId() ?? "";

// 兼容旧链接里的 stock_number 参数
const code = computed(
  () =>
    (route.query.code as string) ||
    (route.query.stock_number as string) ||
    DEFAULT_CODE
);
const codeInput = ref("");

// ---------- 行情 ----------

const info = ref<StockInfo | null>(null);
const bars = ref<DailyBar[]>([]);
const ticks = ref<RealTick[]>([]);
const intradayIsToday = ref(false);
const loadingChart = ref(false);
const notFound = ref(false);

const chartMode = ref<"intraday" | "kline" | "close">("intraday");
const chartModes = [
  { label: "分时", value: "intraday" },
  { label: "日 K", value: "kline" },
  { label: "收盘走势", value: "close" },
];
const range = ref(60);
const ranges = [
  { label: "近一周", value: 7 },
  { label: "近一月", value: 30 },
  { label: "近两月", value: 60 },
  { label: "近一年", value: 365 },
];

// 日线日期是交易所本地日期，要和本地日期比；toISOString 是 UTC，东八区早上 8 点前会差一天
const todayKey = () => new Date().toLocaleDateString("en-CA");
const lastBar = computed(() => bars.value[bars.value.length - 1]);
// 昨收：最后一根日线如果是今天，就取它前一根
const prevClose = computed(() => {
  const list = bars.value;
  if (!list.length) return null;
  const last = list[list.length - 1];
  const isToday = last.getTime?.slice(0, 10) === todayKey();
  const prev = isToday ? list[list.length - 2] : last;
  return prev ? Number(prev.closePrice) : null;
});
const liveQuote = ref<QuoteUpdate | null>(null);
const lastPrice = computed(() => {
  if (liveQuote.value) return Number(liveQuote.value.price);
  const t = ticks.value[ticks.value.length - 1];
  if (t) return Number(t.newPrice);
  return lastBar.value ? Number(lastBar.value.closePrice) : null;
});
const change = computed(() =>
  lastPrice.value != null && prevClose.value != null
    ? lastPrice.value - prevClose.value
    : null
);
const changePercent = computed(() =>
  change.value != null && prevClose.value
    ? (change.value / prevClose.value) * 100
    : null
);
const changeClass = computed(() =>
  !change.value ? "" : change.value > 0 ? "kc-rise" : "kc-fall"
);
const quoteTimeText = computed(() => {
  if (liveQuote.value) {
    // SSE 带 UTC 时区，先转本地时间；旧读接口返回的无时区字符串仍沿用原格式。
    return `更新于 ${new Date(liveQuote.value.ts).toLocaleString("zh-CN", {
      hour12: false,
    })}`;
  }
  const t =
    ticks.value[ticks.value.length - 1]?.getTime ?? lastBar.value?.getTime;
  return t ? `更新于 ${formatDateTime(t)}` : "暂无行情";
});

const facts = computed(() => {
  const b = lastBar.value;
  return [
    { label: "开盘", value: formatNumber(b?.openPrice) },
    { label: "最高", value: formatNumber(b?.highestPrice) },
    { label: "最低", value: formatNumber(b?.lowestPrice) },
    { label: "昨收", value: formatNumber(prevClose.value) },
    {
      label: "换手率",
      value: b?.turnoverRate != null ? `${formatNumber(b.turnoverRate)}%` : "—",
    },
    {
      label: "振幅",
      value: b?.amplitude != null ? `${formatNumber(b.amplitude)}%` : "—",
    },
  ];
});

// A 股交易时段：9:30–11:30、13:00–15:00（只按本地时间粗略判断，周末休市）
function isTradingHours(now = new Date()): boolean {
  const day = now.getDay();
  if (day === 0 || day === 6) return false;
  const m = now.getHours() * 60 + now.getMinutes();
  return (m >= 570 && m <= 690) || (m >= 780 && m <= 900);
}
const marketOpen = ref(isTradingHours());

const chartHasData = computed(() =>
  chartMode.value === "intraday"
    ? ticks.value.length > 0
    : bars.value.length > 0
);

const toTime = (s: string) => new Date(s).getTime();

const intradaySeries = computed(() => [
  {
    name: "成交价",
    data: ticks.value.map((t) => [toTime(t.getTime), Number(t.newPrice)]),
  },
]);
const intradayOptions = computed(() => ({
  colors: [changeColor()],
  xaxis: { type: "datetime", labels: { datetimeUTC: false } },
  yaxis: { labels: { formatter: (v: number) => v.toFixed(2) } },
  fill: { type: "gradient", gradient: { opacityFrom: 0.3, opacityTo: 0.02 } },
  tooltip: { x: { format: "HH:mm" } },
  annotations:
    prevClose.value != null
      ? {
          yaxis: [
            {
              y: prevClose.value,
              strokeDashArray: 4,
              borderColor: cssVar("--kc-text-faint"),
              label: {
                text: "昨收",
                borderWidth: 0,
                style: {
                  background: "transparent",
                  color: cssVar("--kc-text-faint"),
                },
              },
            },
          ],
        }
      : {},
}));

const candleSeries = computed(() => [
  {
    name: "日K",
    data: bars.value.map((b) => ({
      x: toTime(b.getTime),
      y: [b.openPrice, b.highestPrice, b.lowestPrice, b.closePrice].map(Number),
    })),
  },
]);
const candleOptions = computed(() => ({
  xaxis: { type: "datetime", labels: { datetimeUTC: false } },
  yaxis: {
    tooltip: { enabled: true },
    labels: { formatter: (v: number) => v.toFixed(2) },
  },
  plotOptions: {
    candlestick: {
      colors: { upward: cssVar("--kc-rise"), downward: cssVar("--kc-fall") },
      wick: { useFillColor: true },
    },
  },
}));

const closeSeries = computed(() => [
  {
    name: "收盘价",
    data: bars.value.map((b) => [toTime(b.getTime), Number(b.closePrice)]),
  },
]);
const closeOptions = computed(() => ({
  xaxis: { type: "datetime", labels: { datetimeUTC: false } },
  yaxis: { labels: { formatter: (v: number) => v.toFixed(2) } },
  fill: { type: "gradient", gradient: { opacityFrom: 0.3, opacityTo: 0.02 } },
  tooltip: { x: { format: "yyyy-MM-dd" } },
}));

// 读主题变量时依赖 theme.resolved，图表配置在切换明暗后跟着重算
function cssVar(name: string): string {
  void theme.resolved;
  return getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
}
function changeColor(): string {
  if (!change.value) return cssVar("--kc-info");
  return cssVar(change.value > 0 ? "--kc-rise" : "--kc-fall");
}

async function loadDaily() {
  const since = new Date(Date.now() - range.value * 86_400_000);
  bars.value = await getDailyBars(code.value, since).catch(() => []);
}

async function loadIntraday() {
  try {
    const r = await getIntraday(code.value);
    ticks.value = r.ticks;
    intradayIsToday.value = r.today;
  } catch {
    ticks.value = [];
  }
  marketOpen.value = isTradingHours();
}

async function loadMarket() {
  loadingChart.value = true;
  try {
    const [stock] = await Promise.all([
      getStockInfo(code.value).catch(() => null),
      loadDaily(),
      loadIntraday(),
    ]);
    info.value = stock;
    notFound.value = !stock && !bars.value.length && !ticks.value.length;
  } finally {
    loadingChart.value = false;
  }
}

function switchCode() {
  const value = codeInput.value.trim();
  if (!/^[A-Za-z0-9.]{1,12}$/.test(value)) {
    ElMessage.warning("请输入股票代码，例如 000001");
    return;
  }
  codeInput.value = "";
  router.push({ path: "/trade", query: { code: value } });
}

// ---------- 账户、自选 ----------

const asset = ref<UserAsset | null>(null);
const positions = ref<Position[]>([]);
const pendingOrders = ref<PendingOrder[]>([]);
const watchCodes = ref<string[]>([]);
const watchBusy = ref(false);

const inWatchlist = computed(() => watchCodes.value.includes(code.value));
const heldQuantity = computed(() =>
  positions.value
    .filter((p) => p.symbol === code.value)
    .reduce((s, p) => s + Number(p.quantity), 0)
);
const myOrders = computed(() =>
  pendingOrders.value.filter(
    (o) => o.stockNumber === code.value && o.status === "pending"
  )
);

async function loadAccount() {
  const [a, p, o, w] = await Promise.all([
    getAssets(userId).catch(() => null),
    getPositions(userId).catch(() => []),
    getPendingOrders(userId).catch(() => []),
    getWatchlist(userId).catch(() => []),
  ]);
  asset.value = a;
  positions.value = p;
  pendingOrders.value = o;
  watchCodes.value = w.map((x) => x.stockNumber);
}

async function toggleWatch() {
  watchBusy.value = true;
  try {
    if (inWatchlist.value) {
      await removeWatch(code.value, userId);
      watchCodes.value = watchCodes.value.filter((c) => c !== code.value);
      ElMessage.success("已移出自选");
    } else {
      await addWatch({
        stockNumber: code.value,
        userId: Number(userId),
        pickTime: new Date().toISOString(),
        importanceRate: 5,
      });
      watchCodes.value.push(code.value);
      ElMessage.success("已加入自选");
    }
  } catch {
    ElMessage.error("操作失败，请稍后再试");
  } finally {
    watchBusy.value = false;
  }
}

async function cancelOrder(o: PendingOrder) {
  const ok = await ElMessageBox.confirm("撤销这笔挂单？", "撤单", {
    type: "warning",
    confirmButtonText: "撤单",
    cancelButtonText: "取消",
  }).catch(() => false);
  if (!ok) return;
  try {
    await cancelPendingOrder(o.pendingOrderId);
    ElMessage.success("已撤单");
    await loadAccount();
  } catch {
    ElMessage.error("撤单失败");
  }
}

// ---------- 下单 ----------

const sides = [
  { label: "买入", value: "buy" },
  { label: "卖出", value: "sell" },
];
const order = reactive({
  side: "buy" as "buy" | "sell",
  type: "market" as "market" | "limit",
  quantity: 100,
  price: 0,
});
const submitting = ref(false);

const unitPrice = computed(() =>
  order.type === "limit" ? order.price : lastPrice.value ?? 0
);
const estimate = computed(() => order.quantity * (unitPrice.value || 0));
const submitLabel = computed(
  () =>
    `${order.type === "market" ? "市价" : "限价"}${
      order.side === "buy" ? "买入" : "卖出"
    } ${info.value?.stockName || code.value}`
);
const quickQuantities = computed(() => {
  if (order.side === "sell") {
    const held = heldQuantity.value;
    return [
      { label: "1/4", value: Math.floor(held / 4) },
      { label: "1/2", value: Math.floor(held / 2) },
      { label: "全部", value: held },
    ];
  }
  const cash = Number(asset.value?.accountBalance ?? 0);
  const max = unitPrice.value
    ? Math.floor(cash / unitPrice.value / 100) * 100
    : 0;
  return [
    { label: "1/4 仓", value: Math.floor(max / 400) * 100 },
    { label: "1/2 仓", value: Math.floor(max / 200) * 100 },
    { label: "最大", value: max },
  ];
});

// 切换股票时把限价默认填成最新价
watch(lastPrice, (p) => {
  if (p != null && (!order.price || order.type === "market")) {
    order.price = Number(p.toFixed(2));
  }
});

function errorText(err: unknown, fallback: string): string {
  const data = (err as { response?: { data?: unknown } })?.response?.data;
  if (typeof data === "string" && data) return data;
  const msg = (data as { message?: string } | undefined)?.message;
  return msg || fallback;
}

async function submitOrder() {
  if (!order.quantity || order.quantity <= 0) {
    ElMessage.warning("数量必须大于 0");
    return;
  }
  if (order.type === "limit" && !(order.price > 0)) {
    ElMessage.warning("请填写委托价格");
    return;
  }
  if (order.side === "sell" && order.quantity > heldQuantity.value) {
    ElMessage.warning(`持仓不足，当前持有 ${heldQuantity.value} 股`);
    return;
  }
  submitting.value = true;
  try {
    const req = {
      userId,
      symbol: code.value,
      side: order.side,
      quantity: order.quantity,
      // 成交价由服务端决定；限价单的期望价就是委托价
      expectedPrice:
        order.type === "limit" ? order.price : lastPrice.value ?? 0,
    };
    if (order.type === "market") {
      await placeMarketOrder(req);
      ElMessage.success("委托已成交");
    } else {
      await placeLimitOrder(req);
      ElMessage.success("挂单成功，价格满足时自动成交");
    }
    await loadAccount();
  } catch (err) {
    ElMessage.error(errorText(err, "下单失败，请稍后再试"));
  } finally {
    submitting.value = false;
  }
}

// ---------- 涨跌竞猜 ----------

const yesterday = ref<Prediction | null>(null);
const guessing = ref<"" | "up" | "down">("");
// 昨天猜的是今天的涨跌，和「昨收 → 最新价」比较
const yesterdayCorrect = computed(() => {
  if (!yesterday.value || change.value == null) return null;
  const actual = change.value >= 0 ? "up" : "down";
  return actual === yesterday.value.direction;
});

async function loadPrediction() {
  yesterday.value = await getYesterdayPrediction(userId, code.value).catch(
    () => null
  );
}

async function guess(direction: "up" | "down") {
  guessing.value = direction;
  try {
    await submitPrediction({
      userId,
      stockNumber: code.value,
      time: new Date().toISOString(),
      direction,
    });
    ElMessage.success(
      `已记录：今天看${direction === "up" ? "涨" : "跌"}，明天来看结果`
    );
  } catch {
    ElMessage.error("提交失败");
  } finally {
    guessing.value = "";
  }
}

// ---------- 生命周期 ----------

const quoteStream = useQuoteStream(
  computed(() => [code.value]),
  (quote) => {
    if (quote.symbol !== code.value) return;
    liveQuote.value = quote;
    const point = {
      stockNumber: quote.symbol,
      getTime: quote.ts,
      newPrice: Number(quote.price),
    };
    const last = ticks.value[ticks.value.length - 1];
    // 展示最近的报价样本，初始历史仍来自原分时读接口；不把 SSE 称为逐笔全量数据。
    if (!last || Date.parse(last.getTime) <= Date.parse(quote.ts)) {
      if (last?.getTime === quote.ts)
        ticks.value[ticks.value.length - 1] = point;
      else ticks.value.push(point);
      if (ticks.value.length > 5000) ticks.value.shift();
    }
    intradayIsToday.value = true;
    marketOpen.value = isTradingHours();
  }
);

watch(
  code,
  () => {
    info.value = null;
    liveQuote.value = null;
    bars.value = [];
    ticks.value = [];
    loadMarket();
    loadPrediction();
  },
  { immediate: true }
);

onMounted(loadAccount);
</script>

<style scoped lang="scss">
.quote {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px 32px;
  padding: 20px 24px;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  box-shadow: var(--kc-shadow);

  &__id {
    min-width: 160px;
  }

  &__name {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 4px;

    h2 {
      font-size: 20px;
    }
  }

  &__price {
    display: flex;
    align-items: baseline;
    gap: 12px;
  }

  &__last {
    font-size: 32px;
    font-weight: 700;
    line-height: 1;
  }

  &__delta {
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: 13px;
  }

  &__facts {
    display: grid;
    grid-template-columns: repeat(3, auto);
    gap: 6px 24px;
    margin: 0;

    div {
      display: flex;
      gap: 8px;
      font-size: 13px;
    }

    dt {
      color: var(--kc-text-faint);
    }

    dd {
      margin: 0;
      font-weight: 500;
    }
  }

  &__actions {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-left: auto;
  }

  &__search {
    width: 150px;
  }
}

.trade-main {
  align-items: start;
}

.trade-chart {
  min-height: 400px;
  padding: 12px 12px 4px;
}

.trade-side {
  display: flex;
  flex-direction: column;
  gap: var(--kc-gap);
}

.ticket__side {
  margin-bottom: 16px;
  padding: 3px;

  &--buy {
    --el-segmented-item-selected-bg-color: var(--kc-rise);
  }

  &--sell {
    --el-segmented-item-selected-bg-color: var(--kc-fall);
  }
}

.ticket {
  &__input {
    width: 100%;
  }

  &__quick {
    display: flex;
    gap: 6px;
    margin-top: 8px;

    .el-button {
      flex: 1;
      margin: 0;
    }
  }

  &__summary {
    margin: 4px 0 16px;
    padding: 12px 14px;
    border-radius: var(--kc-radius-sm);
    background: var(--kc-surface-muted);

    div {
      display: flex;
      justify-content: space-between;
      padding: 3px 0;
      font-size: 13px;
    }

    dt {
      color: var(--kc-text-muted);
    }

    dd {
      margin: 0;
      font-weight: 600;
    }
  }

  &__submit {
    width: 100%;
    color: #fff;
    border: none;

    &--buy {
      background: var(--kc-rise);
    }

    &--sell {
      background: var(--kc-fall);
    }

    &:hover,
    &:focus {
      color: #fff;
      opacity: 0.9;
    }
  }

  &__note {
    margin-top: 10px;
    font-size: 12px;
    color: var(--kc-text-faint);
    text-align: center;
  }
}

.guess {
  &__last {
    display: flex;
    align-items: center;
    gap: 4px;
    margin-bottom: 14px;
  }

  &__buttons {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;

    .el-button {
      margin: 0;
    }
  }

  &__up {
    --el-button-text-color: var(--kc-rise);
    --el-button-bg-color: var(--kc-rise-soft);
    --el-button-border-color: transparent;
    --el-button-hover-text-color: #fff;
    --el-button-hover-bg-color: var(--kc-rise);
    --el-button-hover-border-color: transparent;
  }

  &__down {
    --el-button-text-color: var(--kc-fall);
    --el-button-bg-color: var(--kc-fall-soft);
    --el-button-border-color: transparent;
    --el-button-hover-text-color: #fff;
    --el-button-hover-bg-color: var(--kc-fall);
    --el-button-hover-border-color: transparent;
  }
}

@media (max-width: 767px) {
  .quote {
    padding: 16px;

    &__facts {
      grid-template-columns: repeat(2, auto);
    }

    &__actions {
      margin-left: 0;
      width: 100%;
    }

    &__search {
      flex: 1;
    }
  }
}
</style>
