<template>
  <div class="kc-page">
    <KcPanel
      title="查询条件"
      subtitle="按代码、名称、交易所和日期范围查历史日线"
    >
      <el-form
        :model="form"
        label-position="top"
        class="query-form"
        @submit.prevent="search(1)"
      >
        <el-form-item label="股票代码">
          <el-input
            v-model="form.stockNumber"
            placeholder="如 000001"
            clearable
          />
        </el-form-item>
        <el-form-item label="股票名称">
          <el-input
            v-model="form.stockName"
            placeholder="支持模糊匹配"
            clearable
          />
        </el-form-item>
        <el-form-item label="交易所">
          <el-select v-model="form.exchangePlace" placeholder="全部" clearable>
            <el-option label="深交所 SZ" value="sz" />
            <el-option label="上交所 SH" value="sh" />
            <el-option label="北交所 BJ" value="bj" />
          </el-select>
        </el-form-item>
        <el-form-item label="日期范围" class="query-form__range">
          <el-date-picker
            v-model="form.range"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始"
            end-placeholder="结束"
            unlink-panels
          />
        </el-form-item>
        <div class="query-form__actions">
          <el-button @click="reset">重置</el-button>
          <el-button
            type="primary"
            native-type="submit"
            :icon="Search"
            :loading="loading"
            >查询</el-button
          >
        </div>
      </el-form>
    </KcPanel>

    <KcPanel :title="searched ? `查询结果（${total} 条）` : '查询结果'" flush>
      <template #actions>
        <el-button :icon="Printer" :disabled="!rows.length" @click="print"
          >打印本页</el-button
        >
      </template>
      <el-table
        v-loading="loading"
        :data="rows"
        :empty-text="searched ? '没有符合条件的数据' : '填写条件后点击查询'"
      >
        <el-table-column label="股票" min-width="150">
          <template #default="{ row }">
            <router-link
              :to="`/trade?code=${row.stockNumber}`"
              class="kc-stock-cell"
            >
              <strong>{{ row.stockName }}</strong>
              <span>{{ row.stockNumber }}</span>
            </router-link>
          </template>
        </el-table-column>
        <el-table-column label="交易所" width="90">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{
              exchangeLabel(row.exchangePlace)
            }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="日期" min-width="120">
          <template #default="{ row }">{{ formatDate(row.getTime) }}</template>
        </el-table-column>
        <el-table-column label="开盘" min-width="100" align="right">
          <template #default="{ row }"
            ><span class="kc-num">{{
              formatNumber(row.openPrice)
            }}</span></template
          >
        </el-table-column>
        <el-table-column label="收盘" min-width="100" align="right">
          <template #default="{ row }"
            ><span class="kc-num">{{
              formatNumber(row.closePrice)
            }}</span></template
          >
        </el-table-column>
        <el-table-column label="涨跌" min-width="100" align="right">
          <template #default="{ row }">
            <KcChange :value="dayChange(row)" percent />
          </template>
        </el-table-column>
        <el-table-column label="" width="90" align="right">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              @click="router.push(`/trade?code=${row.stockNumber}`)"
              >看行情</el-button
            >
          </template>
        </el-table-column>
      </el-table>
      <div class="kc-pagination history-pager">
        <el-pagination
          :current-page="page"
          :page-size="PAGE_SIZE"
          :total="total"
          layout="total, prev, pager, next"
          hide-on-single-page
          @current-change="search"
        />
      </div>
    </KcPanel>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { Printer, Search } from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcChange from "@/components/ui/KcChange.vue";
import { detailQuery, exchangeLabel, type DetailQueryRow } from "@/api/trading";
import { formatDate, formatNumber } from "@/core/helpers/format";

const PAGE_SIZE = 15;
const router = useRouter();

const defaults = () => ({
  stockNumber: "000001",
  stockName: "",
  exchangePlace: "",
  range: [] as string[],
});
const form = reactive(defaults());
const rows = ref<DetailQueryRow[]>([]);
const total = ref(0);
const page = ref(1);
const loading = ref(false);
const searched = ref(false);

// 当日涨跌：收盘相对开盘
const dayChange = (r: DetailQueryRow) =>
  r.openPrice
    ? ((Number(r.closePrice) - Number(r.openPrice)) / Number(r.openPrice)) * 100
    : null;

async function search(p = 1) {
  loading.value = true;
  try {
    const data = await detailQuery({
      page: p,
      size: PAGE_SIZE,
      stockNumber: form.stockNumber.trim(),
      stockName: form.stockName.trim(),
      exchangePlace: form.exchangePlace,
      beginTime: form.range?.[0] ?? "",
      endTime: form.range?.[1] ?? "",
    });
    rows.value = data.records ?? [];
    total.value = data.total ?? 0;
    page.value = p;
    searched.value = true;
  } catch {
    ElMessage.error("查询失败，请稍后再试");
  } finally {
    loading.value = false;
  }
}

function reset() {
  Object.assign(form, defaults());
  rows.value = [];
  total.value = 0;
  searched.value = false;
}

// 只打印当前页的数据，内容全部转义后写进新窗口
function print() {
  const esc = (v: unknown) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const body = rows.value
    .map(
      (r) =>
        `<tr><td>${esc(r.stockNumber)}</td><td>${esc(
          r.stockName
        )}</td><td>${esc(r.exchangePlace)}</td><td>${esc(
          formatDate(r.getTime)
        )}</td><td>${esc(r.openPrice)}</td><td>${esc(r.closePrice)}</td></tr>`
    )
    .join("");
  const w = window.open("", "", "width=900,height=640");
  if (!w) return;
  w.document.write(
    `<html><head><title>历史行情</title><style>body{font-family:sans-serif}table{width:100%;border-collapse:collapse}td,th{border:1px solid #ddd;padding:6px;text-align:left}</style></head><body><h2>历史行情</h2><table><thead><tr><th>代码</th><th>名称</th><th>交易所</th><th>日期</th><th>开盘</th><th>收盘</th></tr></thead><tbody>${body}</tbody></table></body></html>`
  );
  w.document.close();
  w.print();
}
</script>

<style scoped lang="scss">
.query-form {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 0 16px;
  align-items: end;

  &__range {
    grid-column: span 2;

    :deep(.el-date-editor) {
      width: 100%;
    }
  }

  &__actions {
    grid-column: 1 / -1;
    display: flex;
    justify-content: flex-end;
    gap: 8px;
  }

  :deep(.el-select) {
    width: 100%;
  }

  @media (max-width: 767px) {
    &__range {
      grid-column: auto;
    }
  }
}

.history-pager {
  padding: 0 16px 16px;
}
</style>
