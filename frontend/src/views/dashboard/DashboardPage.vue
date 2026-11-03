<template>
  <div class="kc-page">
    <section class="dash-hero">
      <div>
        <p class="dash-hero__date">{{ today }}</p>
        <h2 class="dash-hero__title">{{ greeting }}，{{ displayName }}</h2>
        <p class="dash-hero__sub">
          {{ summaryLine }}
        </p>
      </div>
      <div class="dash-hero__actions">
        <el-button
          type="primary"
          :icon="TrendCharts"
          @click="router.push('/trade')"
          >去交易</el-button
        >
        <el-button :icon="MagicStick" @click="router.push('/assistant')"
          >问问小祥</el-button
        >
      </div>
    </section>

    <div class="kc-grid kc-grid--stats">
      <KcStat
        label="总资产"
        :icon="Coin"
        tone="brand"
        :loading="loading"
        :value="formatMoney(totalAssets)"
        hint="可用资金 + 持仓市值"
      />
      <KcStat
        label="可用资金"
        :icon="Wallet"
        tone="info"
        :loading="loading"
        :value="formatMoney(asset?.accountBalance)"
      />
      <KcStat
        label="持仓市值"
        :icon="PieChart"
        tone="violet"
        :loading="loading"
        :value="formatMoney(marketValue)"
      >
        <template #hint> 浮动盈亏 <KcChange :value="floatingPnl" /> </template>
      </KcStat>
      <KcStat
        label="挂单中"
        :icon="Timer"
        tone="warning"
        :loading="loading"
        :value="`${pendingCount} 笔`"
        :hint="`共持有 ${positions.length} 只股票`"
      />
    </div>

    <div class="kc-grid kc-grid--main-side">
      <KcPanel title="持仓" subtitle="按最新价估算市值">
        <template #actions>
          <el-button text type="primary" @click="router.push('/portfolio')"
            >全部持仓</el-button
          >
        </template>
        <el-empty
          v-if="!loading && !positions.length"
          description="还没有持仓，去行情页买入第一只股票吧"
          :image-size="80"
        >
          <el-button type="primary" @click="router.push('/trade')"
            >去交易</el-button
          >
        </el-empty>
        <div v-else class="dash-holdings">
          <KcChart
            v-if="allocation.series.length"
            type="donut"
            :height="240"
            :series="allocation.series"
            :options="allocation.options"
            class="dash-holdings__chart"
          />
          <ul class="dash-list dash-holdings__list">
            <li
              v-for="p in topPositions"
              :key="p.positionId"
              class="dash-list__row"
            >
              <router-link
                :to="`/trade?code=${p.symbol}`"
                class="dash-list__main"
              >
                <strong>{{ quotes.nameOf(p.symbol) || p.symbol }}</strong>
                <span class="kc-faint"
                  >{{ p.symbol }} · {{ p.quantity }} 股</span
                >
              </router-link>
              <div class="dash-list__end">
                <span class="kc-num">{{ formatMoney(valueOf(p)) }}</span>
                <KcChange :value="pnlPercentOf(p)" percent />
              </div>
            </li>
          </ul>
        </div>
      </KcPanel>

      <KcPanel title="自选股" flush>
        <template #actions>
          <el-button text type="primary" @click="router.push('/watchlist')"
            >管理</el-button
          >
        </template>
        <el-empty
          v-if="!loading && !watchlist.length"
          description="还没有自选股"
          :image-size="70"
        />
        <ul v-else class="dash-list dash-list--padded">
          <li
            v-for="w in watchlist.slice(0, 7)"
            :key="w.stockNumber"
            class="dash-list__row"
          >
            <router-link
              :to="`/trade?code=${w.stockNumber}`"
              class="dash-list__main"
            >
              <strong>{{
                quotes.nameOf(w.stockNumber) || w.stockNumber
              }}</strong>
              <span class="kc-faint">{{ w.stockNumber }}</span>
            </router-link>
            <span class="kc-num dash-list__price">{{
              formatNumber(quotes.priceOf(w.stockNumber))
            }}</span>
          </li>
        </ul>
      </KcPanel>
    </div>

    <div class="kc-grid kc-grid--thirds">
      <KcPanel title="最近成交" flush>
        <template #actions>
          <el-button
            text
            type="primary"
            @click="router.push('/portfolio?tab=trades')"
            >全部</el-button
          >
        </template>
        <el-empty
          v-if="!loading && !trades.length"
          description="暂无成交"
          :image-size="70"
        />
        <ul v-else class="dash-list dash-list--padded">
          <li v-for="t in recentTrades" :key="t.tradeId" class="dash-list__row">
            <div class="dash-list__main">
              <strong>
                <el-tag
                  size="small"
                  :type="isBuy(t.tradeType) ? 'danger' : 'success'"
                  disable-transitions
                  >{{ isBuy(t.tradeType) ? "买" : "卖" }}</el-tag
                >
                {{ quotes.nameOf(t.symbol) || t.symbol }}
              </strong>
              <span class="kc-faint">{{ formatRelative(t.tradeTime) }}</span>
            </div>
            <div class="dash-list__end">
              <span class="kc-num">{{ t.quantity }} 股</span>
              <span class="kc-faint kc-num">@ {{ formatNumber(t.price) }}</span>
            </div>
          </li>
        </ul>
      </KcPanel>

      <KcPanel title="待办" flush>
        <template #actions>
          <el-button text type="primary" @click="router.push('/todos')"
            >全部</el-button
          >
        </template>
        <el-empty
          v-if="!loading && !pendingTodos.length"
          description="没有待办，轻松一下"
          :image-size="70"
        />
        <ul v-else class="dash-list dash-list--padded">
          <li
            v-for="t in pendingTodos.slice(0, 5)"
            :key="t.id"
            class="dash-list__row"
          >
            <div class="dash-list__main">
              <strong class="kc-ellipsis">{{ t.title }}</strong>
              <span class="kc-faint">{{
                t.limit_Time
                  ? `截止 ${formatLocalDate(t.limit_Time)}`
                  : "无截止日期"
              }}</span>
            </div>
            <el-tag v-if="isOverdue(t.limit_Time)" size="small" type="danger"
              >已逾期</el-tag
            >
          </li>
        </ul>
      </KcPanel>

      <KcPanel title="最新资讯" flush>
        <template #actions>
          <el-button text type="primary" @click="router.push('/news')"
            >更多</el-button
          >
        </template>
        <el-empty
          v-if="!loading && !news.length"
          description="暂无资讯"
          :image-size="70"
        />
        <ul v-else class="dash-list dash-list--padded">
          <li v-for="a in news" :key="a.articleId" class="dash-list__row">
            <a
              v-if="safeExternalUrl(a.link)"
              :href="safeExternalUrl(a.link)"
              target="_blank"
              rel="noopener noreferrer"
              class="dash-list__main"
            >
              <strong class="dash-news-title">{{ a.title }}</strong>
              <span class="kc-faint"
                >{{ a.author || "未知来源" }} ·
                {{ formatRelative(a.publishDate) }}</span
              >
            </a>
            <div v-else class="dash-list__main">
              <strong class="dash-news-title">{{ a.title }}</strong>
              <span class="kc-faint">{{ formatRelative(a.publishDate) }}</span>
            </div>
          </li>
        </ul>
      </KcPanel>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  Coin,
  MagicStick,
  PieChart,
  Timer,
  TrendCharts,
  Wallet,
} from "@element-plus/icons-vue";
import ApiService from "@/core/services/ApiService";
import JwtService from "@/core/services/JwtService";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcStat from "@/components/ui/KcStat.vue";
import KcChange from "@/components/ui/KcChange.vue";
import KcChart from "@/components/ui/KcChart.vue";
import { useAuthStore } from "@/stores/auth";
import { useQuotes } from "@/composables/useQuotes";
import {
  getAssets,
  getPendingOrders,
  getPositions,
  getTrades,
  getWatchlist,
  type PendingOrder,
  type Position,
  type TradeRecord,
  type UserAsset,
  type WatchItem,
} from "@/api/trading";
import { getTodos, type Todo } from "@/api/personal";
import type { PageResult, RssArticle } from "@/views/news/types";
import {
  formatLocalDate,
  formatMoney,
  formatNumber,
  formatRelative,
  safeExternalUrl,
} from "@/core/helpers/format";

const router = useRouter();
const auth = useAuthStore();
const quotes = useQuotes();
const userId = JwtService.getUserId() ?? "";

const loading = ref(true);
const asset = ref<UserAsset | null>(null);
const positions = ref<Position[]>([]);
const pending = ref<PendingOrder[]>([]);
const trades = ref<TradeRecord[]>([]);
const watchlist = ref<WatchItem[]>([]);
const todos = ref<Todo[]>([]);
const news = ref<RssArticle[]>([]);

const displayName = computed(() => auth.user.name || "交易员");
const today = new Date().toLocaleDateString("zh-CN", {
  year: "numeric",
  month: "long",
  day: "numeric",
  weekday: "long",
});
const greeting = (() => {
  const h = new Date().getHours();
  if (h < 6) return "夜深了";
  if (h < 12) return "早上好";
  if (h < 14) return "中午好";
  if (h < 18) return "下午好";
  return "晚上好";
})();

const priceOrEntry = (p: Position) => quotes.priceOf(p.symbol) ?? p.entryPrice;
const valueOf = (p: Position) => Number(p.quantity) * Number(priceOrEntry(p));
const costOf = (p: Position) => Number(p.quantity) * Number(p.entryPrice);
const pnlPercentOf = (p: Position) => {
  const cost = costOf(p);
  return cost ? ((valueOf(p) - cost) / cost) * 100 : null;
};

const marketValue = computed(() =>
  positions.value.reduce((sum, p) => sum + valueOf(p), 0)
);
const floatingPnl = computed(() =>
  positions.value.length
    ? positions.value.reduce((sum, p) => sum + valueOf(p) - costOf(p), 0)
    : null
);
const totalAssets = computed(() =>
  asset.value ? Number(asset.value.accountBalance) + marketValue.value : null
);
const pendingCount = computed(
  () => pending.value.filter((o) => o.status === "pending").length
);
const topPositions = computed(() =>
  [...positions.value].sort((a, b) => valueOf(b) - valueOf(a)).slice(0, 5)
);
const recentTrades = computed(() =>
  [...trades.value]
    .sort((a, b) => (b.tradeTime ?? "").localeCompare(a.tradeTime ?? ""))
    .slice(0, 5)
);
const pendingTodos = computed(() =>
  todos.value
    .filter((t) => t.status !== "finished")
    .sort((a, b) => (a.limit_Time ?? "9").localeCompare(b.limit_Time ?? "9"))
);

const summaryLine = computed(() => {
  if (loading.value) return "正在汇总你的账户…";
  const parts = [`${positions.value.length} 只持仓`];
  if (pendingCount.value) parts.push(`${pendingCount.value} 笔挂单等待成交`);
  if (pendingTodos.value.length)
    parts.push(`${pendingTodos.value.length} 项待办`);
  return `今天你有 ${parts.join("、")}。`;
});

const allocation = computed(() => {
  const items = topPositions.value;
  return {
    series: items.map((p) => Math.round(valueOf(p) * 100) / 100),
    options: {
      labels: items.map((p) => quotes.nameOf(p.symbol) || p.symbol),
      legend: { show: false },
      stroke: { width: 0 },
      plotOptions: {
        pie: {
          donut: {
            size: "72%",
            labels: {
              show: true,
              total: {
                show: true,
                label: "持仓市值",
                formatter: () => formatMoney(marketValue.value),
              },
            },
          },
        },
      },
      tooltip: { y: { formatter: (v: number) => formatMoney(v) } },
    },
  };
});

const isBuy = (type?: string) => (type ?? "").toLowerCase().includes("buy");
const isOverdue = (date?: string | null) =>
  !!date && new Date(date).getTime() < new Date().setHours(0, 0, 0, 0);

// 各块数据互不依赖，某一块失败只让那一块显示为空
async function settle<T>(p: Promise<T>, fallback: T): Promise<T> {
  try {
    return await p;
  } catch {
    return fallback;
  }
}

async function load() {
  loading.value = true;
  const [a, pos, pend, tr, wl, td, nw] = await Promise.all([
    settle(getAssets(userId), null),
    settle(getPositions(userId), []),
    settle(getPendingOrders(userId), []),
    settle(getTrades(userId), []),
    settle(getWatchlist(userId), []),
    settle(getTodos(), []),
    settle(
      ApiService.query("/rss/articles", { params: { page: 1, size: 5 } }).then(
        (r) => (r.data as PageResult<RssArticle>).records ?? []
      ),
      [] as RssArticle[]
    ),
  ]);
  asset.value = a;
  positions.value = pos;
  pending.value = pend;
  trades.value = tr;
  watchlist.value = [...wl].sort((x, y) => y.importanceRate - x.importanceRate);
  todos.value = td;
  news.value = nw;
  // 名称和最新价拿到之前先用代码、成本价显示
  loading.value = false;
  await quotes.refresh([
    ...pos.map((p) => p.symbol),
    ...watchlist.value.slice(0, 7).map((w) => w.stockNumber),
  ]);
  await quotes.refresh(
    tr.map((t) => t.symbol),
    false
  );
}

onMounted(load);
</script>

<style scoped lang="scss">
.dash-hero {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  padding: 24px 28px;
  border-radius: var(--kc-radius);
  color: #fff;
  background: radial-gradient(
      circle at 85% 20%,
      rgba(255, 255, 255, 0.18),
      transparent 40%
    ),
    linear-gradient(135deg, #0f5132 0%, #12a142 60%, #17c653 100%);

  > div:first-child {
    flex: 1;
    min-width: 240px;
  }

  &__date {
    font-size: 13px;
    opacity: 0.8;
  }

  &__title {
    margin-top: 4px;
    font-size: 24px;
    font-weight: 700;
    color: #fff;
  }

  &__sub {
    margin-top: 6px;
    opacity: 0.9;
  }

  &__actions {
    display: flex;
    gap: 8px;

    :deep(.el-button--primary) {
      --el-button-bg-color: #fff;
      --el-button-border-color: #fff;
      --el-button-text-color: #0f5132;
      --el-button-hover-bg-color: rgba(255, 255, 255, 0.9);
      --el-button-hover-border-color: transparent;
      --el-button-hover-text-color: #0f5132;
    }

    :deep(.el-button:not(.el-button--primary)) {
      --el-button-bg-color: rgba(255, 255, 255, 0.14);
      --el-button-border-color: rgba(255, 255, 255, 0.35);
      --el-button-text-color: #fff;
      --el-button-hover-bg-color: rgba(255, 255, 255, 0.24);
      --el-button-hover-border-color: rgba(255, 255, 255, 0.5);
      --el-button-hover-text-color: #fff;
    }
  }
}

.dash-holdings {
  display: grid;
  grid-template-columns: 240px minmax(0, 1fr);
  align-items: center;
  gap: 20px;

  @media (max-width: 767px) {
    grid-template-columns: minmax(0, 1fr);
  }
}

.dash-list {
  list-style: none;
  margin: 0;
  padding: 0;

  &--padded {
    padding: 4px 20px 12px;
  }

  &__row {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 11px 0;
    border-bottom: 1px dashed var(--kc-border);

    &:last-child {
      border-bottom: none;
    }
  }

  &__main {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-width: 0;
    gap: 2px;
    color: inherit;

    strong {
      display: flex;
      align-items: center;
      gap: 6px;
      font-weight: 600;
      min-width: 0;
    }

    span {
      font-size: 12px;
    }
  }

  a.dash-list__main:hover strong {
    color: var(--kc-brand);
  }

  &__end {
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 2px;
    font-size: 13px;
  }

  &__price {
    font-weight: 600;
  }
}

.dash-news-title {
  display: -webkit-box !important;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  line-height: 1.45;
}
</style>
