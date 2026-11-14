<template>
  <div class="kc-page">
    <KcPanel
      title="自选股"
      :subtitle="`共 ${
        items.length
      } 只，按关注度排序；${quoteStream.statusText()}`"
      flush
    >
      <template #actions>
        <form class="watch-add" @submit.prevent="add">
          <el-input
            v-model="newCode"
            placeholder="输入代码添加自选"
            :prefix-icon="Plus"
            maxlength="12"
          />
          <el-button type="primary" native-type="submit" :loading="adding"
            >添加</el-button
          >
        </form>
        <el-button
          :icon="Refresh"
          circle
          :loading="refreshing"
          @click="refreshPrices"
        />
      </template>

      <el-table
        v-loading="loading"
        :data="sorted"
        empty-text="还没有自选股，输入代码添加一只"
      >
        <el-table-column label="股票" min-width="160">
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
        <el-table-column label="最新价" min-width="110" align="right">
          <template #default="{ row }">
            <span class="kc-num price">{{
              formatNumber(quotes.priceOf(row.stockNumber))
            }}</span>
          </template>
        </el-table-column>
        <el-table-column label="关注度" min-width="190">
          <template #default="{ row }">
            <el-rate
              :model-value="row.importanceRate / 2"
              allow-half
              @change="(v: number) => rate(row, v)"
            />
          </template>
        </el-table-column>
        <el-table-column label="加入时间" min-width="120">
          <template #default="{ row }">{{ formatDate(row.pickTime) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="140" align="right">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              @click="router.push(`/trade?code=${row.stockNumber}`)"
              >交易</el-button
            >
            <el-button link type="danger" @click="remove(row)">移除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </KcPanel>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { Plus, Refresh } from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import JwtService from "@/core/services/JwtService";
import { useQuoteStream } from "@/composables/useQuoteStream";
import { useQuotes } from "@/composables/useQuotes";
import {
  addWatch,
  getWatchlist,
  removeWatch,
  updateWatch,
  type WatchItem,
} from "@/api/trading";
import { formatDate, formatNumber } from "@/core/helpers/format";

const router = useRouter();
const quotes = useQuotes();
const userId = JwtService.getUserId() ?? "";

const items = ref<WatchItem[]>([]);
const loading = ref(true);
const refreshing = ref(false);
const adding = ref(false);
const newCode = ref("");

const sorted = computed(() =>
  [...items.value].sort((a, b) => b.importanceRate - a.importanceRate)
);

async function load() {
  loading.value = true;
  try {
    items.value = await getWatchlist(userId);
  } catch {
    ElMessage.error("加载自选股失败");
  } finally {
    loading.value = false;
  }
  await refreshPrices();
}

async function refreshPrices() {
  refreshing.value = true;
  await quotes.refresh(items.value.map((i) => i.stockNumber));
  refreshing.value = false;
}

async function add() {
  const code = newCode.value.trim();
  if (!/^[A-Za-z0-9.]{1,12}$/.test(code)) {
    ElMessage.warning("请输入股票代码，例如 000001");
    return;
  }
  if (items.value.some((i) => i.stockNumber === code)) {
    ElMessage.info("已经在自选里了");
    return;
  }
  adding.value = true;
  try {
    const item: WatchItem = {
      stockNumber: code,
      userId: Number(userId),
      pickTime: new Date().toISOString(),
      importanceRate: 6,
    };
    await addWatch(item);
    items.value.push(item);
    newCode.value = "";
    ElMessage.success("已添加");
    await quotes.refresh([code]);
  } catch {
    ElMessage.error("添加失败，请检查代码");
  } finally {
    adding.value = false;
  }
}

// 评分组件是 0–5 颗星（可半星），后端存 0–10
async function rate(item: WatchItem, stars: number) {
  const old = item.importanceRate;
  item.importanceRate = Math.round(stars * 2);
  try {
    await updateWatch({ ...item, userId: Number(userId) });
  } catch {
    item.importanceRate = old;
    ElMessage.error("保存失败");
  }
}

async function remove(item: WatchItem) {
  const name = quotes.nameOf(item.stockNumber) || item.stockNumber;
  const ok = await ElMessageBox.confirm(`把「${name}」移出自选？`, "移除自选", {
    type: "warning",
    confirmButtonText: "移除",
    cancelButtonText: "取消",
  }).catch(() => false);
  if (!ok) return;
  try {
    await removeWatch(item.stockNumber, userId);
    items.value = items.value.filter((i) => i.stockNumber !== item.stockNumber);
    ElMessage.success("已移除");
  } catch {
    ElMessage.error("移除失败");
  }
}

const quoteStream = useQuoteStream(
  computed(() => items.value.map((item) => item.stockNumber)),
  (quote) => quotes.updatePrice(quote.symbol, Number(quote.price))
);
onMounted(load);
</script>

<style scoped lang="scss">
.watch-add {
  display: flex;
  gap: 8px;

  .el-input {
    width: 200px;
  }
}

.price {
  font-weight: 600;
}
</style>
