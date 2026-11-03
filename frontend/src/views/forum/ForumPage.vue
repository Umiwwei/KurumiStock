<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--main-side">
      <KcPanel flush>
        <template #title>
          <el-segmented v-model="scope" :options="scopes" />
        </template>
        <template #actions>
          <el-input
            v-model="keyword"
            :prefix-icon="Search"
            placeholder="搜索标题、内容"
            clearable
            class="kc-toolbar__search"
          />
          <el-select v-model="sort" style="width: 120px">
            <el-option
              v-for="s in sorts"
              :key="s.value"
              :label="s.label"
              :value="s.value"
            />
          </el-select>
        </template>

        <div v-loading="loading" class="forum-list">
          <el-empty
            v-if="!loading && !paged.length"
            :description="
              scope === 'mine' ? '你还没有发过帖子' : '没有符合条件的帖子'
            "
          >
            <el-button type="primary" @click="router.push('/forum/new')"
              >发布第一篇</el-button
            >
          </el-empty>
          <router-link
            v-for="p in paged"
            :key="p.postId"
            :to="`/forum/post/${p.postId}`"
            class="post-row"
          >
            <KcAvatar
              :name="authorName(p.userId)"
              :src="authorAvatar(p.userId)"
              :size="40"
            />
            <div class="post-row__main">
              <div class="post-row__title">
                <el-tag
                  v-if="p.status === 'top'"
                  size="small"
                  type="warning"
                  effect="dark"
                  >置顶</el-tag
                >
                <el-tag
                  v-if="p.status === 'essence'"
                  size="small"
                  type="success"
                  effect="dark"
                  >精华</el-tag
                >
                <h3>{{ p.title }}</h3>
              </div>
              <p v-if="p.content" class="post-row__excerpt">
                {{ excerpt(p.content) }}
              </p>
              <div class="post-row__meta">
                <span>{{ authorName(p.userId) }}</span>
                <span>{{ formatRelative(p.createTime) }}</span>
                <el-tag size="small" effect="plain" disable-transitions>{{
                  categoryLabel(p.category)
                }}</el-tag>
              </div>
            </div>
            <div class="post-row__stats">
              <span title="浏览"
                ><el-icon><View /></el-icon>{{ p.viewCount ?? 0 }}</span
              >
              <span title="评论"
                ><el-icon><ChatDotRound /></el-icon
                >{{ p.commentCount ?? 0 }}</span
              >
              <span title="点赞"
                ><el-icon><Star /></el-icon>{{ p.likeCount ?? 0 }}</span
              >
            </div>
          </router-link>
        </div>

        <div class="kc-pagination forum-pager">
          <el-pagination
            v-model:current-page="page"
            :page-size="PAGE_SIZE"
            :total="filtered.length"
            layout="total, prev, pager, next"
            hide-on-single-page
          />
        </div>
      </KcPanel>

      <aside class="forum-side">
        <KcPanel>
          <div class="forum-cta">
            <h3>有想法？</h3>
            <p class="kc-muted">分享你的交易思路、策略或复盘。</p>
            <el-button
              type="primary"
              :icon="EditPen"
              @click="router.push('/forum/new')"
              >发布帖子</el-button
            >
          </div>
        </KcPanel>
        <KcPanel title="分类">
          <div class="forum-cats">
            <button
              type="button"
              class="forum-cat"
              :class="{ 'is-active': !category }"
              @click="category = ''"
            >
              <span>全部</span><b>{{ scoped.length }}</b>
            </button>
            <button
              v-for="c in FORUM_CATEGORIES"
              :key="c.value"
              type="button"
              class="forum-cat"
              :class="{ 'is-active': category === c.value }"
              @click="category = c.value"
            >
              <span>{{ c.label }}</span
              ><b>{{ countOf(c.value) }}</b>
            </button>
          </div>
        </KcPanel>
        <el-alert
          type="info"
          :closable="false"
          title="社区内容由用户发布，不构成投资建议。"
        />
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  ChatDotRound,
  EditPen,
  Search,
  Star,
  View,
} from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcAvatar from "@/components/ui/KcAvatar.vue";
import JwtService from "@/core/services/JwtService";
import {
  fetchProfiles,
  type PublicProfile,
} from "@/core/services/ProfileService";
import {
  FORUM_CATEGORIES,
  categoryLabel,
  getPosts,
  type ForumPost,
} from "@/api/community";
import { formatRelative } from "@/core/helpers/format";

const PAGE_SIZE = 12;
const route = useRoute();
const router = useRouter();
const myId = Number(JwtService.getUserId());

const scopes = [
  { label: "全部帖子", value: "all" },
  { label: "我的帖子", value: "mine" },
];
const sorts = [
  { label: "最新发布", value: "createTime" },
  { label: "最多点赞", value: "likeCount" },
  { label: "最多评论", value: "commentCount" },
  { label: "最多浏览", value: "viewCount" },
];

const scope = ref(route.query.mine ? "mine" : "all");
const sort = ref<"createTime" | "likeCount" | "commentCount" | "viewCount">(
  "createTime"
);
const category = ref("");
const keyword = ref("");
const page = ref(1);
const loading = ref(true);
const posts = ref<ForumPost[]>([]);
const authors = ref(new Map<number, PublicProfile>());

const scoped = computed(() =>
  scope.value === "mine"
    ? posts.value.filter((p) => p.userId === myId)
    : posts.value
);
const filtered = computed(() => {
  const k = keyword.value.trim().toLowerCase();
  const list = scoped.value.filter(
    (p) =>
      (!category.value || p.category === category.value) &&
      (!k ||
        p.title.toLowerCase().includes(k) ||
        (p.content ?? "").toLowerCase().includes(k))
  );
  // 置顶的永远在最前
  const pinned = (p: ForumPost) => (p.status === "top" ? 1 : 0);
  return list.sort((a, b) => {
    if (pinned(a) !== pinned(b)) return pinned(b) - pinned(a);
    if (sort.value === "createTime")
      return (b.createTime ?? "").localeCompare(a.createTime ?? "");
    return (b[sort.value] ?? 0) - (a[sort.value] ?? 0);
  });
});
const paged = computed(() =>
  filtered.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE)
);
watch([scope, sort, category, keyword], () => (page.value = 1));
watch(scope, (s) =>
  router.replace({
    query: { ...route.query, mine: s === "mine" ? "1" : undefined },
  })
);

const countOf = (c: string) =>
  scoped.value.filter((p) => p.category === c).length;
const authorName = (id: number) => authors.value.get(id)?.username ?? "用户";
const authorAvatar = (id: number) =>
  authors.value.get(id)?.avatarUrl || undefined;
const excerpt = (text: string) => text.replace(/\s+/g, " ").slice(0, 120);

onMounted(async () => {
  try {
    posts.value = await getPosts();
  } catch {
    ElMessage.error("加载帖子失败");
  } finally {
    loading.value = false;
  }
  try {
    const profiles = await fetchProfiles(posts.value.map((p) => p.userId));
    authors.value = new Map(profiles.map((u) => [u.userId, u]));
  } catch {
    // 拿不到作者资料时显示「用户」
  }
});
</script>

<style scoped lang="scss">
.forum-list {
  min-height: 200px;
}

.post-row {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 18px 20px;
  border-bottom: 1px solid var(--kc-border);
  color: inherit;
  transition: background 0.15s;

  &:hover {
    background: var(--kc-surface-hover);

    h3 {
      color: var(--kc-brand);
    }
  }

  &__main {
    flex: 1;
    min-width: 0;
  }

  &__title {
    display: flex;
    align-items: center;
    gap: 6px;

    h3 {
      font-size: 15px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
  }

  &__excerpt {
    margin-top: 4px;
    font-size: 13px;
    color: var(--kc-text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__meta {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 8px;
    font-size: 12px;
    color: var(--kc-text-faint);
  }

  &__stats {
    display: flex;
    gap: 14px;
    flex-shrink: 0;
    font-size: 12px;
    color: var(--kc-text-faint);

    span {
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }
  }
}

.forum-pager {
  padding: 0 16px 16px;
}

.forum-side {
  display: flex;
  flex-direction: column;
  gap: var(--kc-gap);
}

.forum-cta {
  h3 {
    font-size: 16px;
  }

  p {
    margin: 4px 0 14px;
    font-size: 13px;
  }

  .el-button {
    width: 100%;
  }
}

.forum-cats {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.forum-cat {
  display: flex;
  justify-content: space-between;
  padding: 9px 12px;
  border: none;
  border-radius: var(--kc-radius-sm);
  background: transparent;
  color: var(--kc-text-muted);
  font: inherit;
  cursor: pointer;

  b {
    font-weight: 500;
    color: var(--kc-text-faint);
  }

  &:hover {
    background: var(--kc-surface-hover);
  }

  &.is-active {
    background: var(--kc-brand-soft);
    color: var(--kc-brand);
    font-weight: 600;
  }
}

@media (max-width: 767px) {
  .post-row__stats {
    display: none;
  }
}
</style>
