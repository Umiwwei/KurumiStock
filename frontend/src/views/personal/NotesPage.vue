<template>
  <div class="notes">
    <aside class="notes__list" :class="{ 'is-hidden-mobile': editing }">
      <div class="notes__list-head">
        <el-input
          v-model="keyword"
          :prefix-icon="Search"
          placeholder="搜索笔记"
          clearable
        />
        <el-tooltip content="新建笔记">
          <el-button type="primary" :icon="Plus" circle @click="startNew" />
        </el-tooltip>
      </div>
      <el-scrollbar v-loading="loading" class="notes__scroll">
        <el-empty
          v-if="!loading && !filtered.length"
          description="还没有笔记"
          :image-size="70"
        />
        <button
          v-for="n in filtered"
          :key="n.articleId"
          type="button"
          class="note-item"
          :class="{ 'is-active': form.articleId === n.articleId }"
          @click="select(n)"
        >
          <strong>{{ n.title || "无标题" }}</strong>
          <p>{{ preview(n.content) }}</p>
          <span>{{ formatRelative(n.updateTime || n.createTime) }}</span>
        </button>
      </el-scrollbar>
    </aside>

    <section class="notes__editor" :class="{ 'is-hidden-mobile': !editing }">
      <template v-if="editing">
        <header class="editor-head">
          <el-button
            class="editor-head__back"
            :icon="ArrowLeft"
            text
            circle
            @click="editing = false"
          />
          <span class="kc-faint editor-head__state">{{
            form.articleId
              ? `上次保存 ${formatDateTime(form.updateTime || form.createTime)}`
              : "新笔记"
          }}</span>
          <el-button
            v-if="form.articleId"
            :icon="Download"
            text
            @click="exportNote"
            >导出</el-button
          >
          <el-button
            v-if="form.articleId"
            :icon="Delete"
            text
            type="danger"
            @click="remove"
            >删除</el-button
          >
          <el-button
            type="primary"
            :loading="saving"
            :disabled="!dirty"
            @click="save"
            >保存</el-button
          >
        </header>
        <input
          v-model="form.title"
          class="editor-title"
          placeholder="标题"
          maxlength="200"
        />
        <textarea
          v-model="form.content"
          class="editor-body"
          placeholder="记录交易计划、复盘心得……"
          @keydown.meta.s.prevent="save"
          @keydown.ctrl.s.prevent="save"
        />
      </template>
      <div v-else class="editor-empty">
        <el-icon :size="48"><Notebook /></el-icon>
        <p>选一篇笔记，或者</p>
        <el-button type="primary" :icon="Plus" @click="startNew"
          >新建笔记</el-button
        >
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { onBeforeRouteLeave } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  ArrowLeft,
  Delete,
  Download,
  Notebook,
  Plus,
  Search,
} from "@element-plus/icons-vue";
import JwtService from "@/core/services/JwtService";
import {
  createNote,
  deleteNote,
  getNotes,
  updateNote,
  type Note,
} from "@/api/personal";
import { saveBlob } from "@/core/helpers/download";
import { formatDateTime, formatRelative } from "@/core/helpers/format";

const userId = JwtService.getUserId() ?? "";
const notes = ref<Note[]>([]);
const loading = ref(true);
const saving = ref(false);
const keyword = ref("");
const editing = ref(false);
const form = reactive<Note>({ title: "", content: "" });
// 打开时的内容，用来判断有没有改动
const snapshot = ref("");

const dirty = computed(
  () => JSON.stringify([form.title, form.content]) !== snapshot.value
);
const filtered = computed(() => {
  const k = keyword.value.trim().toLowerCase();
  return [...notes.value]
    .filter(
      (n) =>
        !k ||
        n.title.toLowerCase().includes(k) ||
        n.content.toLowerCase().includes(k)
    )
    .sort((a, b) =>
      (b.updateTime || b.createTime || "").localeCompare(
        a.updateTime || a.createTime || ""
      )
    );
});
const preview = (text: string) =>
  (text || "").replace(/\s+/g, " ").slice(0, 60) || "（空）";

function fill(n?: Note) {
  Object.assign(
    form,
    {
      articleId: undefined,
      title: "",
      content: "",
      createTime: undefined,
      updateTime: undefined,
    },
    n
  );
  snapshot.value = JSON.stringify([form.title, form.content]);
  editing.value = true;
}

async function confirmDiscard(): Promise<boolean> {
  if (!editing.value || !dirty.value) return true;
  return ElMessageBox.confirm("当前笔记还没保存，放弃修改？", "未保存", {
    type: "warning",
    confirmButtonText: "放弃",
    cancelButtonText: "继续编辑",
  })
    .then(() => true)
    .catch(() => false);
}

async function select(n: Note) {
  if (n.articleId === form.articleId) return;
  if (await confirmDiscard()) fill(n);
}

async function startNew() {
  if (await confirmDiscard()) fill();
}

async function load() {
  loading.value = true;
  try {
    notes.value = await getNotes(userId);
  } catch {
    ElMessage.error("加载笔记失败");
  } finally {
    loading.value = false;
  }
}

async function save() {
  if (!dirty.value || saving.value) return;
  if (!form.title.trim() && !form.content.trim()) {
    ElMessage.warning("写点什么再保存吧");
    return;
  }
  saving.value = true;
  try {
    const payload = {
      title: form.title.trim() || "无标题",
      content: form.content,
    };
    const saved = form.articleId
      ? await updateNote({ ...payload, articleId: form.articleId })
      : await createNote(payload);
    await load();
    const fresh = notes.value.find(
      (n) => n.articleId === (saved?.articleId ?? form.articleId)
    );
    fill(fresh ?? { ...payload, articleId: saved?.articleId });
    ElMessage.success("已保存");
  } catch {
    ElMessage.error("保存失败");
  } finally {
    saving.value = false;
  }
}

async function remove() {
  if (!form.articleId) return;
  const ok = await ElMessageBox.confirm(
    `删除「${form.title || "无标题"}」？`,
    "删除笔记",
    {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    }
  ).catch(() => false);
  if (!ok) return;
  try {
    await deleteNote(form.articleId);
    notes.value = notes.value.filter((n) => n.articleId !== form.articleId);
    editing.value = false;
    Object.assign(form, { articleId: undefined, title: "", content: "" });
    snapshot.value = JSON.stringify(["", ""]);
    ElMessage.success("已删除");
  } catch {
    ElMessage.error("删除失败");
  }
}

function exportNote() {
  saveBlob(`${form.title}\n\n${form.content}`, `${form.title || "笔记"}.txt`);
}

onBeforeRouteLeave(() => confirmDiscard());
onMounted(load);
</script>

<style scoped lang="scss">
.notes {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  height: calc(100vh - var(--kc-header-height) - 48px - 50px);
  min-height: 480px;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  box-shadow: var(--kc-shadow);
  overflow: hidden;

  &__list {
    display: flex;
    flex-direction: column;
    min-height: 0;
    border-right: 1px solid var(--kc-border);
  }

  &__list-head {
    display: flex;
    gap: 8px;
    padding: 14px;
    border-bottom: 1px solid var(--kc-border);
  }

  &__scroll {
    flex: 1;
    min-height: 0;
    padding: 8px;
  }

  &__editor {
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
}

.note-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  width: 100%;
  padding: 12px;
  border: none;
  border-radius: var(--kc-radius-sm);
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;

  strong,
  p {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  p {
    font-size: 13px;
    color: var(--kc-text-muted);
  }

  span {
    font-size: 11px;
    color: var(--kc-text-faint);
  }

  &:hover {
    background: var(--kc-surface-hover);
  }

  &.is-active {
    background: var(--kc-brand-soft);
  }
}

.editor-head {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--kc-border);

  &__back {
    display: none;
  }

  &__state {
    flex: 1;
    font-size: 12px;
  }

  .el-button + .el-button {
    margin-left: 0;
  }
}

.editor-title,
.editor-body {
  border: none;
  outline: none;
  background: transparent;
  color: var(--kc-text);
  font: inherit;
}

.editor-title {
  padding: 20px 28px 8px;
  font-size: 22px;
  font-weight: 600;
}

.editor-body {
  flex: 1;
  min-height: 0;
  padding: 8px 28px 28px;
  font-size: 15px;
  line-height: 1.9;
  resize: none;
}

.editor-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: var(--kc-text-faint);
}

@media (max-width: 767px) {
  .notes {
    grid-template-columns: minmax(0, 1fr);
    height: calc(100vh - var(--kc-header-height) - 32px - 50px);
  }

  .is-hidden-mobile {
    display: none;
  }

  .editor-head__back {
    display: inline-flex;
  }

  .editor-title {
    padding: 16px 16px 6px;
  }

  .editor-body {
    padding: 6px 16px 16px;
  }
}
</style>
