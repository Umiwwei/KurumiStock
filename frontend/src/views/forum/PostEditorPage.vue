<template>
  <div class="kc-page editor-page">
    <KcPanel title="发布帖子" subtitle="发布后所有用户都能看到">
      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        @submit.prevent="submit"
      >
        <el-form-item label="标题" prop="title">
          <el-input
            v-model="form.title"
            maxlength="100"
            show-word-limit
            placeholder="一句话说清楚主题"
          />
        </el-form-item>
        <el-form-item label="分类" prop="category">
          <el-radio-group v-model="form.category">
            <el-radio-button
              v-for="c in FORUM_CATEGORIES"
              :key="c.value"
              :value="c.value"
              >{{ c.label }}</el-radio-button
            >
          </el-radio-group>
        </el-form-item>
        <el-form-item label="标签">
          <el-input
            v-model="form.tags"
            placeholder="多个标签用逗号分隔，例如：银行, 低估值"
          />
        </el-form-item>
        <el-form-item label="正文" prop="content">
          <el-input
            v-model="form.content"
            type="textarea"
            :autosize="{ minRows: 10, maxRows: 24 }"
            maxlength="10000"
            show-word-limit
            placeholder="分享你的观点、分析或复盘"
          />
        </el-form-item>
        <div class="editor-actions">
          <el-button @click="router.back()">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving"
            >发布</el-button
          >
        </div>
      </el-form>
    </KcPanel>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import KcPanel from "@/components/ui/KcPanel.vue";
import { FORUM_CATEGORIES, createPost } from "@/api/community";

const router = useRouter();
const formRef = ref<FormInstance>();
const saving = ref(false);
const form = reactive({
  title: "",
  category: "discussion",
  tags: "",
  content: "",
});

const rules: FormRules = {
  title: [
    {
      required: true,
      whitespace: true,
      message: "请填写标题",
      trigger: "blur",
    },
  ],
  category: [{ required: true, message: "请选择分类", trigger: "change" }],
  content: [
    {
      required: true,
      whitespace: true,
      message: "请填写正文",
      trigger: "blur",
    },
  ],
};

async function submit() {
  if (!(await formRef.value?.validate().catch(() => false))) return;
  saving.value = true;
  try {
    await createPost({
      title: form.title.trim(),
      category: form.category,
      tags: form.tags.trim(),
      content: form.content,
    });
    ElMessage.success("发布成功");
    router.push("/forum");
  } catch {
    ElMessage.error("发布失败，请稍后再试");
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.editor-page {
  max-width: 880px;
  margin: 0 auto;
  width: 100%;
}

.editor-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
