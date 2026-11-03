<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--stats">
      <KcStat
        label="待处理"
        :icon="Clock"
        tone="warning"
        :value="waiting.length"
        :loading="loading"
      />
      <KcStat
        label="已逾期"
        :icon="WarningFilled"
        tone="rise"
        :value="overdue.length"
        :loading="loading"
      />
      <KcStat
        label="已完成"
        :icon="CircleCheck"
        tone="brand"
        :value="finished.length"
        :loading="loading"
      />
    </div>

    <KcPanel flush>
      <template #title>
        <el-segmented v-model="filter" :options="filters" />
      </template>
      <template #actions>
        <el-input
          v-model="keyword"
          :prefix-icon="Search"
          placeholder="搜索标题、内容、类型"
          clearable
          class="kc-toolbar__search"
        />
        <el-button type="primary" :icon="Plus" @click="openEditor()"
          >新建待办</el-button
        >
      </template>

      <div v-loading="loading" class="todo-list">
        <el-empty
          v-if="!loading && !shown.length"
          :description="
            filter === 'finished' ? '还没有完成的事项' : '没有待办，轻松一下'
          "
          :image-size="80"
        />
        <div
          v-for="t in shown"
          :key="t.id"
          class="todo"
          :class="{ 'is-done': t.status === 'finished' }"
        >
          <el-checkbox
            :model-value="t.status === 'finished'"
            size="large"
            :aria-label="`标记「${t.title}」为完成`"
            @change="toggle(t)"
          />
          <div class="todo__main" @click="openEditor(t)">
            <div class="todo__title">
              <strong>{{ t.title }}</strong>
              <el-tag
                v-if="t.type"
                size="small"
                effect="plain"
                disable-transitions
                >{{ t.type }}</el-tag
              >
            </div>
            <p v-if="t.content" class="todo__content">{{ t.content }}</p>
            <div class="todo__meta">
              <span v-if="t.limit_Time" :class="{ 'kc-rise': isOverdue(t) }">
                <el-icon><Calendar /></el-icon>
                {{ isOverdue(t) ? "已逾期 · " : "截止 "
                }}{{ localDate(t.limit_Time) }}
              </span>
              <span v-if="t.begin_Time || t.end_Time">
                {{ localDate(t.begin_Time) || "?" }} →
                {{ localDate(t.end_Time) || "?" }}
              </span>
            </div>
          </div>
          <el-dropdown
            trigger="click"
            @command="(c: string) => onCommand(c, t)"
          >
            <el-button :icon="MoreFilled" text circle />
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="edit" :icon="EditPen"
                  >编辑</el-dropdown-item
                >
                <el-dropdown-item command="delete" :icon="Delete" divided
                  >删除</el-dropdown-item
                >
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </div>
    </KcPanel>

    <el-dialog
      v-model="editorOpen"
      :title="form.id ? '编辑待办' : '新建待办'"
      width="min(560px, 92vw)"
    >
      <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
        <el-form-item label="标题" prop="title">
          <el-input
            v-model="form.title"
            maxlength="100"
            placeholder="要做什么"
          />
        </el-form-item>
        <el-form-item label="说明">
          <el-input
            v-model="form.content"
            type="textarea"
            :rows="3"
            maxlength="1000"
          />
        </el-form-item>
        <div class="form-row">
          <el-form-item label="类型">
            <el-select
              v-model="form.type"
              filterable
              allow-create
              clearable
              placeholder="选择或输入"
            >
              <el-option
                v-for="t in typeOptions"
                :key="t"
                :label="t"
                :value="t"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="截止日期">
            <el-date-picker
              v-model="form.limit_Time"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="可选"
            />
          </el-form-item>
        </div>
        <el-form-item label="计划时间">
          <el-date-picker
            v-model="plan"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始"
            end-placeholder="结束"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editorOpen = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save"
          >保存</el-button
        >
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import {
  ElMessage,
  ElMessageBox,
  type FormInstance,
  type FormRules,
} from "element-plus";
import {
  Calendar,
  CircleCheck,
  Clock,
  Delete,
  EditPen,
  MoreFilled,
  Plus,
  Search,
  WarningFilled,
} from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcStat from "@/components/ui/KcStat.vue";
import { deleteTodo, getTodos, saveTodo, type Todo } from "@/api/personal";
import { formatLocalDate } from "@/core/helpers/format";

const todos = ref<Todo[]>([]);
const loading = ref(true);
const keyword = ref("");
const filter = ref<"waiting" | "finished" | "all">("waiting");
const filters = [
  { label: "待处理", value: "waiting" },
  { label: "已完成", value: "finished" },
  { label: "全部", value: "all" },
];

// 后端是 java.util.Date，序列化成 UTC 时间；按本地时区显示日期
const localDate = formatLocalDate;
const todayStr = () => new Date().toLocaleDateString("en-CA");
const isOverdue = (t: Todo) =>
  t.status !== "finished" &&
  !!t.limit_Time &&
  localDate(t.limit_Time) < todayStr();

const waiting = computed(() =>
  todos.value.filter((t) => t.status !== "finished")
);
const finished = computed(() =>
  todos.value.filter((t) => t.status === "finished")
);
const overdue = computed(() => todos.value.filter(isOverdue));
const typeOptions = computed(
  () =>
    [
      ...new Set([
        "学习",
        "交易",
        "复盘",
        "生活",
        ...todos.value.map((t) => t.type).filter(Boolean),
      ]),
    ] as string[]
);

const shown = computed(() => {
  const base =
    filter.value === "waiting"
      ? waiting.value
      : filter.value === "finished"
      ? finished.value
      : todos.value;
  const k = keyword.value.trim().toLowerCase();
  return base
    .filter(
      (t) =>
        !k ||
        [t.title, t.content, t.type].some((v) =>
          (v ?? "").toLowerCase().includes(k)
        )
    )
    .sort((a, b) => {
      // 没有截止日期的排后面
      const da = localDate(a.limit_Time) || "9999";
      const db = localDate(b.limit_Time) || "9999";
      return da.localeCompare(db);
    });
});

async function load() {
  loading.value = true;
  try {
    todos.value = await getTodos();
  } catch {
    ElMessage.error("加载待办失败");
  } finally {
    loading.value = false;
  }
}

async function toggle(t: Todo) {
  const status = t.status === "finished" ? "waiting" : "finished";
  try {
    await saveTodo({ ...t, status });
    t.status = status;
  } catch {
    ElMessage.error("更新失败");
  }
}

async function onCommand(cmd: string, t: Todo) {
  if (cmd === "edit") return openEditor(t);
  const ok = await ElMessageBox.confirm(`删除「${t.title}」？`, "删除待办", {
    type: "warning",
    confirmButtonText: "删除",
    cancelButtonText: "取消",
  }).catch(() => false);
  if (!ok || t.id == null) return;
  try {
    await deleteTodo(t.id);
    todos.value = todos.value.filter((x) => x.id !== t.id);
    ElMessage.success("已删除");
  } catch {
    ElMessage.error("删除失败");
  }
}

// ---------- 编辑 ----------

const editorOpen = ref(false);
const saving = ref(false);
const formRef = ref<FormInstance>();
const blank = (): Todo => ({
  title: "",
  content: "",
  type: "",
  limit_Time: null,
  begin_Time: null,
  end_Time: null,
  status: "waiting",
});
const form = reactive<Todo>(blank());
type Range = [string, string];
const plan = computed<Range | undefined>({
  get: (): Range | undefined =>
    form.begin_Time && form.end_Time
      ? [form.begin_Time, form.end_Time]
      : undefined,
  set: (v) => {
    form.begin_Time = v?.[0] ?? null;
    form.end_Time = v?.[1] ?? null;
  },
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
};

function openEditor(t?: Todo) {
  Object.assign(form, blank(), { id: undefined });
  if (t) {
    Object.assign(form, t, {
      limit_Time: localDate(t.limit_Time) || null,
      begin_Time: localDate(t.begin_Time) || null,
      end_Time: localDate(t.end_Time) || null,
    });
  }
  editorOpen.value = true;
  formRef.value?.clearValidate();
}

async function save() {
  if (!(await formRef.value?.validate().catch(() => false))) return;
  saving.value = true;
  try {
    await saveTodo({ ...form, title: form.title.trim() });
    editorOpen.value = false;
    ElMessage.success("已保存");
    await load();
  } catch {
    ElMessage.error("保存失败");
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
.todo-list {
  min-height: 160px;
}

.todo {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 14px 20px;
  border-bottom: 1px solid var(--kc-border);

  &:last-child {
    border-bottom: none;
  }

  &:hover {
    background: var(--kc-surface-hover);
  }

  &__main {
    flex: 1;
    min-width: 0;
    padding-top: 6px;
    cursor: pointer;
  }

  &__title {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  &__content {
    margin-top: 4px;
    font-size: 13px;
    color: var(--kc-text-muted);
    white-space: pre-wrap;
  }

  &__meta {
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    margin-top: 6px;
    font-size: 12px;
    color: var(--kc-text-faint);

    span {
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }
  }

  &.is-done &__title strong {
    color: var(--kc-text-faint);
    text-decoration: line-through;
  }
}

.form-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;

  :deep(.el-select),
  :deep(.el-date-editor) {
    width: 100%;
  }
}

// 手机宽度下两列太窄，改成一列
@media (max-width: 767px) {
  .form-row {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
</style>
