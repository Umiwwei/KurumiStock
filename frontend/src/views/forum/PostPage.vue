<template>
  <div class="kc-page post-page">
    <el-skeleton v-if="loading" :rows="8" animated class="post-skeleton" />
    <el-result
      v-else-if="!post"
      icon="warning"
      title="帖子不存在"
      sub-title="可能已被删除"
    >
      <template #extra>
        <el-button type="primary" @click="router.push('/forum')"
          >回到社区</el-button
        >
      </template>
    </el-result>

    <template v-else>
      <article class="post">
        <div class="post__tags">
          <el-tag size="small" effect="plain">{{
            categoryLabel(post.category)
          }}</el-tag>
          <el-tag
            v-for="t in tags"
            :key="t"
            size="small"
            type="info"
            effect="plain"
            >#{{ t }}</el-tag
          >
        </div>
        <h2 class="post__title">{{ post.title }}</h2>
        <div class="post__author">
          <KcAvatar
            :name="nameOf(post.userId)"
            :src="avatarOf(post.userId)"
            :size="40"
          />
          <div>
            <strong>{{ nameOf(post.userId) }}</strong>
            <span class="kc-faint">
              发布于 {{ formatDateTime(post.createTime) }} ·
              {{ post.viewCount ?? 0 }} 次浏览
            </span>
          </div>
        </div>
        <div class="post__content">{{ post.content }}</div>
        <div class="post__actions">
          <el-button
            :type="liked ? 'primary' : 'default'"
            :plain="liked"
            :icon="liked ? StarFilled : Star"
            @click="toggleLike"
            >{{ likeCount }} 赞</el-button
          >
          <el-button :icon="ChatDotRound" @click="focusComposer"
            >评论</el-button
          >
        </div>
      </article>

      <KcPanel :title="`评论 ${comments.length}`">
        <form class="composer" @submit.prevent="submitComment">
          <KcAvatar :name="myName" :size="36" />
          <div class="composer__main">
            <el-input
              ref="composerInput"
              v-model="draft"
              type="textarea"
              :autosize="{ minRows: 2, maxRows: 8 }"
              maxlength="1000"
              show-word-limit
              placeholder="友善发言，理性讨论"
            />
            <div class="composer__actions">
              <el-button
                type="primary"
                native-type="submit"
                :loading="posting"
                :disabled="!draft.trim()"
                >发表评论</el-button
              >
            </div>
          </div>
        </form>

        <el-empty
          v-if="!comments.length"
          description="还没有评论，来抢沙发"
          :image-size="70"
        />
        <ul v-else class="comments">
          <li v-for="c in sortedComments" :key="c.commentId" class="comment">
            <KcAvatar
              :name="nameOf(c.userId)"
              :src="avatarOf(c.userId)"
              :size="34"
            />
            <div class="comment__main">
              <div class="comment__head">
                <strong>{{ nameOf(c.userId) }}</strong>
                <span class="kc-faint">{{ formatRelative(c.createTime) }}</span>
              </div>
              <p class="comment__body">{{ c.content }}</p>
              <div class="comment__actions">
                <button type="button" @click="likeOne(c)">
                  <el-icon><Pointer /></el-icon>{{ c.likeCount ?? 0 }}
                </button>
                <button type="button" @click="replyTo(c)">回复</button>
              </div>
            </div>
          </li>
        </ul>
      </KcPanel>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  ChatDotRound,
  Pointer,
  Star,
  StarFilled,
} from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcAvatar from "@/components/ui/KcAvatar.vue";
import { useAuthStore } from "@/stores/auth";
import {
  fetchProfiles,
  type PublicProfile,
} from "@/core/services/ProfileService";
import {
  categoryLabel,
  createComment,
  getComments,
  getPost,
  likeComment,
  likePost,
  type ForumComment,
  type ForumPost,
} from "@/api/community";
import { formatDateTime, formatRelative } from "@/core/helpers/format";

const props = defineProps<{ id: string }>();
const router = useRouter();
const auth = useAuthStore();

const loading = ref(true);
const post = ref<ForumPost | null>(null);
const comments = ref<ForumComment[]>([]);
const profiles = ref(new Map<number, PublicProfile>());
const liked = ref(false);
const likeCount = ref(0);
const draft = ref("");
const posting = ref(false);
const composerInput = ref<{ focus: () => void } | null>(null);

const myName = computed(() => auth.user.name || "我");
const tags = computed(() =>
  (post.value?.tags ?? "")
    .split(/[,，]/)
    .map((t) => t.trim())
    .filter(Boolean)
);
const sortedComments = computed(() =>
  [...comments.value].sort((a, b) =>
    (a.createTime ?? "").localeCompare(b.createTime ?? "")
  )
);
const nameOf = (id: number) => profiles.value.get(id)?.username ?? "用户";
const avatarOf = (id: number) => profiles.value.get(id)?.avatarUrl || undefined;

async function loadProfiles(ids: number[]) {
  const missing = ids.filter((id) => !profiles.value.has(id));
  if (!missing.length) return;
  try {
    const list = await fetchProfiles(missing);
    const next = new Map(profiles.value);
    list.forEach((p) => next.set(p.userId, p));
    profiles.value = next;
  } catch {
    // 拿不到资料时显示「用户」
  }
}

async function loadComments() {
  comments.value = await getComments(props.id).catch(() => []);
  await loadProfiles(comments.value.map((c) => c.userId));
}

async function toggleLike() {
  if (!post.value) return;
  try {
    // 后端没有「我是否赞过」的查询，打开页面时只能当作没赞过；
    // 点了之后按返回的提示（「点赞成功」/「取消点赞成功」）同步状态，点赞数重新取
    const res = await likePost(post.value.postId);
    liked.value = !String(res.data).startsWith("取消");
    const fresh = await getPost(post.value.postId);
    likeCount.value = fresh.likeCount ?? 0;
  } catch {
    ElMessage.error("操作失败");
  }
}

async function likeOne(c: ForumComment) {
  try {
    // 后端是点赞 / 取消切换，只返回提示文字；重新取一次评论拿准确的点赞数
    await likeComment(c.commentId);
    const fresh = await getComments(props.id);
    const updated = fresh.find((x) => x.commentId === c.commentId);
    if (updated) c.likeCount = updated.likeCount;
  } catch {
    ElMessage.error("点赞失败");
  }
}

function focusComposer() {
  nextTick(() => composerInput.value?.focus());
}

function replyTo(c: ForumComment) {
  draft.value = `@${nameOf(c.userId)} `;
  focusComposer();
}

async function submitComment() {
  const text = draft.value.trim();
  if (!text || !post.value) return;
  posting.value = true;
  try {
    await createComment(post.value.postId, text);
    draft.value = "";
    ElMessage.success("评论已发布");
    await loadComments();
  } catch {
    ElMessage.error("发布评论失败");
  } finally {
    posting.value = false;
  }
}

onMounted(async () => {
  try {
    post.value = await getPost(props.id);
    likeCount.value = post.value?.likeCount ?? 0;
  } catch {
    post.value = null;
  } finally {
    loading.value = false;
  }
  if (post.value) {
    await Promise.all([loadProfiles([post.value.userId]), loadComments()]);
  }
});
</script>

<style scoped lang="scss">
.post-page {
  max-width: 880px;
  margin: 0 auto;
  width: 100%;
}

.post-skeleton {
  padding: 24px;
  background: var(--kc-surface);
  border-radius: var(--kc-radius);
}

.post {
  padding: 28px 32px;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  box-shadow: var(--kc-shadow);

  &__tags {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  &__title {
    margin: 12px 0 16px;
    font-size: 24px;
    line-height: 1.4;
  }

  &__author {
    display: flex;
    align-items: center;
    gap: 12px;
    padding-bottom: 20px;
    border-bottom: 1px solid var(--kc-border);

    div {
      display: flex;
      flex-direction: column;
    }

    span {
      font-size: 12px;
    }
  }

  &__content {
    padding: 24px 0;
    font-size: 15px;
    line-height: 1.9;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  &__actions {
    display: flex;
    gap: 8px;
  }
}

.composer {
  display: flex;
  gap: 12px;
  margin-bottom: 20px;

  &__main {
    flex: 1;
  }

  &__actions {
    display: flex;
    justify-content: flex-end;
    margin-top: 8px;
  }
}

.comments {
  list-style: none;
  margin: 0;
  padding: 0;
}

.comment {
  display: flex;
  gap: 12px;
  padding: 16px 0;
  border-top: 1px solid var(--kc-border);

  &__main {
    flex: 1;
    min-width: 0;
  }

  &__head {
    display: flex;
    align-items: center;
    gap: 8px;

    span {
      font-size: 12px;
    }
  }

  &__body {
    margin: 4px 0 6px;
    line-height: 1.7;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  &__actions {
    display: flex;
    gap: 16px;

    button {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 0;
      border: none;
      background: none;
      color: var(--kc-text-faint);
      font: inherit;
      font-size: 12px;
      cursor: pointer;

      &:hover {
        color: var(--kc-brand);
      }
    }
  }
}

@media (max-width: 767px) {
  .post {
    padding: 20px;
  }
}
</style>
