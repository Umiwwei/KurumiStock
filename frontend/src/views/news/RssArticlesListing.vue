<template>
  <el-card shadow="never" class="kc-page-card">
    <template #header>
      <div class="kc-toolbar">
        <el-select
          v-model="filters.category"
          placeholder="全部分类"
          clearable
          style="width: 180px"
          @change="load(1)"
        >
          <el-option
            v-for="c in categories"
            :key="c.category"
            :label="`${c.category}（${c.count}）`"
            :value="c.category"
          />
        </el-select>
        <el-input
          v-model="filters.author"
          :prefix-icon="User"
          clearable
          placeholder="按作者筛选"
          class="kc-toolbar__search"
          @keyup.enter="load(1)"
          @clear="load(1)"
        />
        <el-button type="primary" :icon="Search" @click="load(1)"
          >筛选</el-button
        >
        <el-button @click="reset">重置</el-button>
      </div>
    </template>

    <div v-loading="loading" class="kc-articles">
      <el-empty
        v-if="!loading && articles.length === 0"
        description="暂无文章"
      />
      <article
        v-for="a in articles"
        :key="a.articleId"
        class="kc-article"
        tabindex="0"
        @click="openArticle(a)"
        @keyup.enter="current = a"
      >
        <h3 class="kc-article__title">{{ a.title }}</h3>
        <div class="kc-article__meta">
          <el-tag
            v-if="a.category"
            size="small"
            effect="plain"
            disable-transitions
          >
            {{ a.category }}
          </el-tag>
          <span v-if="a.author">{{ a.author }}</span>
          <span>{{ formatDateTime(a.publishDate) }}</span>
        </div>
        <p class="kc-article__summary">{{ summary(a) || "（无摘要）" }}</p>
      </article>
    </div>

    <el-pagination
      v-model:current-page="page"
      :page-size="pageSize"
      :total="total"
      layout="total, prev, pager, next"
      class="kc-pagination"
      @current-change="load"
    />
  </el-card>

  <el-dialog
    :model-value="!!current"
    :title="current?.title"
    width="640px"
    @close="current = null"
  >
    <template v-if="current">
      <div class="kc-article__meta">
        <el-tag
          v-if="current.category"
          size="small"
          effect="plain"
          disable-transitions
        >
          {{ current.category }}
        </el-tag>
        <span v-if="current.author">{{ current.author }}</span>
        <span>{{ formatDateTime(current.publishDate) }}</span>
      </div>
      <p class="kc-article__full">{{ summary(current) || "（无摘要）" }}</p>
    </template>
    <template #footer>
      <el-button @click="current = null">关闭</el-button>
      <el-button
        v-if="currentLink"
        type="primary"
        tag="a"
        :href="currentLink"
        target="_blank"
        rel="noopener noreferrer"
      >
        阅读原文
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { Search, User } from "@element-plus/icons-vue";
import ApiService from "@/core/services/ApiService";
import {
  formatDateTime,
  htmlToText,
  safeExternalUrl,
} from "@/core/helpers/format";
import type { PageResult, RssArticle } from "@/views/news/types";

// 只保存标题、摘要和链接（见 design.md「已定事项」），详情里也只显示摘要，全文去原网站看

const articles = ref<RssArticle[]>([]);
const categories = ref<{ category: string; count: number }[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = 12;
const loading = ref(false);
const current = ref<RssArticle | null>(null);
const filters = reactive({ category: "", author: "" });
// 文章链接来自外部 RSS，只放行 http/https
const currentLink = computed(() => safeExternalUrl(current.value?.link));

// RSS 摘要来自外部网站，可能带 HTML，转成纯文本再显示
const summaryCache = new WeakMap<RssArticle, string>();
function summary(a: RssArticle): string {
  if (!summaryCache.has(a)) summaryCache.set(a, htmlToText(a.description));
  return summaryCache.get(a)!;
}

async function load(p = 1) {
  loading.value = true;
  try {
    const { data } = await ApiService.query("/rss/articles", {
      params: {
        page: p,
        size: pageSize,
        category: filters.category || undefined,
        author: filters.author.trim() || undefined,
      },
    });
    const result = data as PageResult<RssArticle>;
    articles.value = result.records ?? [];
    total.value = result.total ?? 0;
    page.value = p;
  } catch {
    ElMessage.error("加载文章失败");
  } finally {
    loading.value = false;
  }
}

async function loadCategories() {
  try {
    const { data } = await ApiService.query("/rss/stats", {});
    categories.value = (data.categoryStats ?? []).filter(
      (c: { category?: string }) => !!c.category
    );
  } catch {
    // 拿不到分类时只是少了下拉选项
  }
}

// 用户在卡片上拖选文字时不弹详情，方便复制标题或摘要
function openArticle(a: RssArticle) {
  if (window.getSelection()?.toString()) return;
  current.value = a;
}

function reset() {
  filters.category = "";
  filters.author = "";
  load(1);
}

onMounted(() => {
  loadCategories();
  load(1);
});
</script>

<style scoped lang="scss">
.kc-articles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 16px;
  min-height: 120px;
}

.kc-article {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 18px;
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  background: var(--kc-surface);
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;

  &:hover,
  &:focus-visible {
    border-color: var(--el-color-primary-light-5);
    box-shadow: var(--kc-shadow);
    outline: none;
  }

  &__title {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    line-height: 1.5;
    color: var(--kc-text);
  }

  &__meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    font-size: 12px;
    color: var(--kc-text-muted);
  }

  &__summary {
    margin: 0;
    font-size: 13px;
    line-height: 1.7;
    color: var(--kc-text-muted);
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }

  &__full {
    margin: 16px 0 0;
    line-height: 1.8;
    white-space: pre-wrap;
    color: var(--kc-text);
  }
}
</style>
