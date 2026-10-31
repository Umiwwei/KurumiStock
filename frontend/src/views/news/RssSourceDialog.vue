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
  Object.assign(
    form,
    { sourceId: undefined, name: "", url: "", category: "" },
    source
  );
  visible.value = true;
}

function close() {
  visible.value = false;
}

async function submit() {
  if (!(await formRef.value?.validate().catch(() => false))) return;
  emit("save", {
    ...form,
    name: form.name.trim(),
    url: form.url.trim(),
    category: form.category?.trim(),
  });
}

defineExpose({ open, close });
</script>
