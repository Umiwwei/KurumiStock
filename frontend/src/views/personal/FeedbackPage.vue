<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--halves">
      <KcPanel
        title="提交反馈"
        subtitle="功能建议、遇到的问题或投诉，我们都会认真看"
      >
        <el-form label-position="top" @submit.prevent="submit">
          <el-form-item label="类型">
            <el-segmented v-model="draft.type" :options="FEEDBACK_TYPES" />
          </el-form-item>
          <el-form-item label="内容">
            <el-input
              v-model="draft.content"
              type="textarea"
              :rows="8"
              maxlength="1000"
              show-word-limit
              placeholder="请尽量描述清楚：在哪个页面、做了什么、看到了什么"
            />
          </el-form-item>
          <el-button
            type="primary"
            native-type="submit"
            :loading="submitting"
            :icon="Promotion"
            >提交</el-button
          >
        </el-form>
      </KcPanel>

      <KcPanel title="我的反馈" :subtitle="`共 ${items.length} 条`" flush>
        <div v-loading="loading" class="fb-list">
          <el-empty
            v-if="!loading && !items.length"
            description="还没有提交过反馈"
            :image-size="70"
          />
          <div v-for="f in sorted" :key="f.feedbackId" class="fb-item">
            <div class="fb-item__head">
              <el-tag
                size="small"
                :type="f.type === 'complaint' ? 'danger' : 'success'"
                effect="plain"
                >{{ feedbackTypeLabel(f.type) }}</el-tag
              >
              <span class="kc-faint">{{ formatDateTime(f.createTime) }}</span>
              <span class="fb-item__spacer" />
              <el-button link type="primary" @click="edit(f)">编辑</el-button>
              <el-button link type="danger" @click="remove(f)">删除</el-button>
            </div>
            <p class="fb-item__content">{{ f.content }}</p>
          </div>
        </div>
      </KcPanel>
    </div>

    <el-dialog v-model="editOpen" title="编辑反馈" width="min(520px, 92vw)">
      <el-form v-if="editing" label-position="top">
        <el-form-item label="类型">
          <el-segmented v-model="editing.type" :options="FEEDBACK_TYPES" />
        </el-form-item>
        <el-form-item label="内容">
          <el-input
            v-model="editing.content"
            type="textarea"
            :rows="6"
            maxlength="1000"
            show-word-limit
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editOpen = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="saveEdit"
          >保存</el-button
        >
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Promotion } from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import JwtService from "@/core/services/JwtService";
import {
  FEEDBACK_TYPES,
  deleteFeedback,
  feedbackTypeLabel,
  getMyFeedback,
  submitFeedback,
  updateFeedback,
  type Feedback,
} from "@/api/personal";
import { formatDateTime } from "@/core/helpers/format";

const userId = JwtService.getUserId() ?? "";
const items = ref<Feedback[]>([]);
const loading = ref(true);
const submitting = ref(false);
const draft = reactive({ type: "survey", content: "" });
const editOpen = ref(false);
const editing = ref<Feedback | null>(null);

const sorted = computed(() =>
  [...items.value].sort((a, b) =>
    (b.createTime ?? "").localeCompare(a.createTime ?? "")
  )
);

async function load() {
  loading.value = true;
  try {
    items.value = await getMyFeedback(userId);
  } catch {
    ElMessage.error("加载反馈失败");
  } finally {
    loading.value = false;
  }
}

async function submit() {
  if (!draft.content.trim()) {
    ElMessage.warning("请填写内容");
    return;
  }
  submitting.value = true;
  try {
    await submitFeedback({
      userId,
      type: draft.type,
      content: draft.content.trim(),
    });
    draft.content = "";
    ElMessage.success("提交成功，感谢反馈");
    await load();
  } catch {
    ElMessage.error("提交失败，请稍后再试");
  } finally {
    submitting.value = false;
  }
}

function edit(f: Feedback) {
  editing.value = { ...f };
  editOpen.value = true;
}

async function saveEdit() {
  if (!editing.value?.content.trim()) {
    ElMessage.warning("内容不能为空");
    return;
  }
  submitting.value = true;
  try {
    await updateFeedback(editing.value);
    editOpen.value = false;
    ElMessage.success("已保存");
    await load();
  } catch {
    ElMessage.error("保存失败");
  } finally {
    submitting.value = false;
  }
}

async function remove(f: Feedback) {
  const ok = await ElMessageBox.confirm("删除这条反馈？", "删除", {
    type: "warning",
    confirmButtonText: "删除",
    cancelButtonText: "取消",
  }).catch(() => false);
  if (!ok || f.feedbackId == null) return;
  try {
    await deleteFeedback(f.feedbackId);
    items.value = items.value.filter((x) => x.feedbackId !== f.feedbackId);
    ElMessage.success("已删除");
  } catch {
    ElMessage.error("删除失败");
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
.fb-list {
  min-height: 160px;
  max-height: 560px;
  overflow-y: auto;
}

.fb-item {
  padding: 14px 20px;
  border-bottom: 1px solid var(--kc-border);

  &:last-child {
    border-bottom: none;
  }

  &__head {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
  }

  &__spacer {
    flex: 1;
  }

  &__content {
    margin-top: 8px;
    line-height: 1.7;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
}
</style>
