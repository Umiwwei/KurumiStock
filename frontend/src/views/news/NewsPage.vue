<template>
  <div class="kc-page">
    <div class="news-filters">
      <div class="news-chips" role="tablist" aria-label="分类">
        <button
          type="button"
          class="news-chip"
          :class="{ 'is-active': !filters.category }"
          @click="pickCategory('')"
        >
          全部
        </button>
        <button
          v-for="c in categories"
          :key="c.category"
          type="button"
          class="news-chip"
          :class="{ 'is-active': filters.category === c.category }"
          @click="pickCategory(c.category)"
        >
          {{ c.category }}<span>{{ c.count }}</span>
        </button>
      </div>
      <el-input
        v-model="filters.author"
        :prefix-icon="Search"
        clearable
        placeholder="按作者 / 来源筛选，回车搜索"
        class="news-filters__search"
        @keyup.enter="load(1)"
        @clear="load(1)"
      />
    </div>

    <div v-loading="loading" class="news-body">
      <el-empty v-if="!loading && !articles.length" description="暂无文章" />

      <template v-else>
        <article
          v-if="lead"
          class="news-lead"
          tabindex="0"
          @click="openArticle(lead)"
          @keyup.enter="current = lead"
        >
          <div class="news-meta">
            <el-tag
              v-if="lead.category"
              size="small"
              effect="dark"
              disable-transitions
              >{{ lead.category }}</el-tag
            >
            <span>{{ lead.author || "未知来源" }}</span>
            <span>{{ formatRelative(lead.publishDate) }}</span>
          </div>
          <h2 class="news-lead__title">{{ lead.title }}</h2>
          <p class="news-lead__summary">{{ summary(lead) || "（无摘要）" }}</p>
        </article>

        <div class="news-grid">
          <article
            v-for="a in rest"
            :key="a.articleId"
            class="news-card"
            tabindex="0"
            @click="openArticle(a)"
            @keyup.enter="current = a"
          >
            <div class="news-meta">
              <el-tag
                v-if="a.category"
                size="small"
                effect="plain"
                disable-transitions
                >{{ a.category }}</el-tag
              >
              <span>{{ formatRelative(a.publishDate) }}</span>
            </div>
            <h3 class="news-card__title">{{ a.title }}</h3>
            <p class="news-card__summary">{{ summary(a) || "（无摘要）" }}</p>
            <span class="news-card__source">{{ a.author || "未知来源" }}</span>
          </article>
        </div>
      </template>
    </div>

    <el-pagination
      v-model:current-page="page"
      :page-size="pageSize"
      :total="total"
      layout="total, prev, pager, next"
      class="kc-pagination"
      hide-on-single-page
      @current-change="load"
    />

    <el-drawer
      :model-value="!!current"
      :title="current?.title"
      size="min(520px, 100%)"
      @close="current = null"
    >
      <template v-if="current">
        <div class="news-meta">
          <el-tag
            v-if="current.category"
            size="small"
            effect="plain"
            disable-transitions
            >{{ current.category }}</el-tag
          >
          <span v-if="current.author">{{ current.author }}</span>
          <span>{{ formatDateTime(current.publishDate) }}</span>
        </div>
        <p class="news-full">{{ summary(current) || "（无摘要）" }}</p>
        <el-alert
          type="info"
          :closable="false"
          title="这里只保存标题和摘要，全文请到原网站阅读。"
          class="news-note"
        />
        <div class="news-actions">
          <el-button
            v-if="currentLink"
            type="primary"
            tag="a"
            :href="currentLink"
            target="_blank"
            rel="noopener noreferrer"
            :icon="Link"
            >阅读原文</el-button
          >
          <el-button :icon="MagicStick" @click="askAssistant(current)"
            >让小祥解读</el-button
          >
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { Link, MagicStick, Search } from "@element-plus/icons-vue";
import ApiService from "@/core/services/ApiService";
import {
  formatDateTime,
  formatRelative,
  htmlToText,
  safeExternalUrl,
} from "@/core/helpers/format";
import type { PageResult, RssArticle } from "@/views/news/types";

// 只保存标题、摘要和链接（见 design.md「已定事项」），详情里也只显示摘要，全文去原网站看

const router = useRouter();
const articles = ref<RssArticle[]>([]);
const categories = ref<{ category: string; count: number }[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = 13;
const loading = ref(false);
const current = ref<RssArticle | null>(null);
const filters = reactive({ category: "", author: "" });
// 文章链接来自外部 RSS，只放行 http/https
const currentLink = computed(() => safeExternalUrl(current.value?.link));

// 第一页的第一篇放大显示
const lead = computed(() => (page.value === 1 ? articles.value[0] : undefined));
const rest = computed(() =>
  lead.value ? articles.value.slice(1) : articles.value
);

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
    // 拿不到分类时只是少了筛选项
  }
}

function pickCategory(c: string) {
  filters.category = c;
  load(1);
}

// 用户在卡片上拖选文字时不弹详情，方便复制标题或摘要
function openArticle(a: RssArticle) {
  if (window.getSelection()?.toString()) return;
  current.value = a;
}

function askAssistant(a: RssArticle) {
  router.push({
    path: "/assistant",
    query: { initialQuery: `帮我解读这条新闻：${a.title}` },
  });
}

onMounted(() => {
  loadCategories();
  load(1);
});
</script>

<style scoped lang="scss">
.news-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;

  &__search {
    width: 280px;
    margin-left: auto;
  }
}

.news-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.news-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border: 1px solid var(--kc-border-strong);
  border-radius: 18px;
  background: var(--kc-surface);
  color: var(--kc-text-muted);
  font: inherit;
  font-size: 13px;
  cursor: pointer;

  span {
    font-size: 11px;
    color: var(--kc-text-faint);
  }

  &:hover {
    color: var(--kc-text);
  }

  &.is-active {
    border-color: var(--kc-brand);
    background: var(--kc-brand);
    color: #fff;

    span {
      color: rgba(255, 255, 255, 0.8);
    }
  }
}

.news-body {
  display: flex;
  flex-direction: column;
  gap: var(--kc-gap);
  min-height: 200px;
}

.news-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: var(--kc-text-muted);
}

%card {
  cursor: pointer;
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  background: var(--kc-surface);
  box-shadow: var(--kc-shadow);
  transition: border-color 0.15s, transform 0.15s;

  &:hover,
  &:focus-visible {
    border-color: var(--el-color-primary-light-5);
    outline: none;
  }
}

.news-lead {
  @extend %card;
  padding: 28px;
  background: linear-gradient(
    120deg,
    var(--kc-brand-soft),
    var(--kc-surface) 60%
  );

  &__title {
    margin: 12px 0 10px;
    font-size: 22px;
    line-height: 1.4;
  }

  &__summary {
    max-width: 860px;
    line-height: 1.8;
    color: var(--kc-text-muted);
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
}

.news-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: var(--kc-gap);
}

.news-card {
  @extend %card;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 18px;

  &__title {
    font-size: 15px;
    line-height: 1.5;
  }

  &__summary {
    flex: 1;
    font-size: 13px;
    line-height: 1.7;
    color: var(--kc-text-muted);
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }

  &__source {
    font-size: 12px;
    color: var(--kc-text-faint);
  }
}

.news-full {
  margin: 16px 0;
  line-height: 1.9;
  white-space: pre-wrap;
}

.news-note {
  margin-bottom: 16px;
}

.news-actions {
  display: flex;
  gap: 8px;
}

@media (max-width: 767px) {
  .news-filters__search {
    width: 100%;
    margin-left: 0;
  }

  .news-lead {
    padding: 20px;
  }
}
</style>
