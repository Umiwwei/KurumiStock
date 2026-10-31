<template>
  <el-dialog
    v-model="visible"
    :title="isEdit ? '编辑 RSS 源' : '添加 RSS 源'"
    width="480px"
    destroy-on-close
  >
    <el-form ref="formRef" :model="form" :rules="rules" label-width="72px">
      <el-form-item label="名称" prop="name">
        <el-input v-model="form.name" placeholder="例如：财新网" />
      </el-form-item>
      <el-form-item label="地址" prop="url">
        <el-input
          v-model="form.url"
          placeholder="https://example.com/rss.xml"
        />
      </el-form-item>
      <el-form-item label="分类" prop="category">
        <el-input v-model="form.category" placeholder="例如：finance" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="submit"
        >保存</el-button
      >
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { reactive, ref } from "vue";
import type { FormInstance, FormRules } from "element-plus";
import type { RssSource } from "@/views/news/types";

defineProps<{ saving?: boolean }>();
const emit = defineEmits<{ save: [source: RssSource] }>();

const visible = ref(false);
const isEdit = ref(false);
const formRef = ref<FormInstance>();
const form = reactive<RssSource>({ name: "", url: "", category: "" });

const rules: FormRules = {
  name: [
    {
      required: true,
      whitespace: true,
      message: "请输入名称",
      trigger: "blur",
    },
  ],
  url: [
    { required: true, message: "请输入 RSS 地址", trigger: "blur" },
    {
      pattern: /^https?:\/\/\S+$/i,
      message: "地址要以 http:// 或 https:// 开头",
      trigger: "blur",
    },
  ],
};

function open(source?: RssSource) {
  isEdit.value = !!source;
  // 只取表单里的字段，不把别的源的状态、抓取时间带进来
  form.sourceId = source?.sourceId;
  form.name = source?.name ?? "";
  form.url = source?.url ?? "";
  form.category = source?.category ?? "";
  visible.value = true;
}

function close() {
  visible.value = false;
}

async function submit() {
  if (!(await formRef.value?.validate().catch(() => false))) return;
  // 只提交表单里能改的字段；编辑时后端 updateById 会跳过没传的字段，启停状态不受影响
  emit("save", {
    sourceId: form.sourceId,
    name: form.name.trim(),
    url: form.url.trim(),
    category: form.category?.trim(),
  });
}

defineExpose({ open, close });
</script>
