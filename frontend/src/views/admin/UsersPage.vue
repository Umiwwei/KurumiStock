<template>
  <div class="kc-page">
    <div class="kc-grid kc-grid--stats">
      <KcStat
        label="用户总数"
        :icon="User"
        tone="info"
        :value="users.length"
        :loading="loading"
      />
      <KcStat
        label="管理员"
        :icon="UserFilled"
        tone="brand"
        :value="adminCount"
        :loading="loading"
      />
      <KcStat
        label="近 30 天注册"
        :icon="Calendar"
        tone="violet"
        :value="recentCount"
        :loading="loading"
      />
    </div>

    <KcPanel title="用户与权限" flush>
      <template #actions>
        <el-input
          v-model="keyword"
          :prefix-icon="Search"
          placeholder="搜索用户名、昵称、邮箱"
          clearable
          class="kc-toolbar__search"
        />
        <el-button :icon="Download" @click="exportFile">导出</el-button>
        <el-button type="primary" :icon="Plus" @click="openEditor()"
          >新建用户</el-button
        >
      </template>

      <el-table v-loading="loading" :data="paged" empty-text="没有用户">
        <el-table-column label="用户" min-width="200">
          <template #default="{ row }">
            <div class="user-cell">
              <KcAvatar :name="row.username" :src="row.avatarUrl" :size="34" />
              <div>
                <strong>{{ row.nickname || row.username }}</strong>
                <span>@{{ row.username }} · ID {{ row.userId }}</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="email" label="邮箱" min-width="200" />
        <el-table-column label="角色" width="150">
          <template #default="{ row }">
            <el-select
              :model-value="roleOf(row.userId)"
              size="small"
              :disabled="row.userId === myId"
              :title="row.userId === myId ? '不能修改自己的角色' : ''"
              @change="(v: number) => changeRole(row, v)"
            >
              <el-option
                v-for="r in ROLES"
                :key="r.value"
                :label="r.label"
                :value="r.value"
              />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="注册时间" min-width="120">
          <template #default="{ row }">{{
            formatDate(row.registerTime) || "—"
          }}</template>
        </el-table-column>
        <el-table-column label="最近登录" min-width="120">
          <template #default="{ row }">{{
            formatRelative(row.lastLoginTime) || "—"
          }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120" align="right" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEditor(row)"
              >编辑</el-button
            >
            <el-button
              link
              type="danger"
              :disabled="row.userId === myId"
              @click="remove(row)"
              >删除</el-button
            >
          </template>
        </el-table-column>
      </el-table>
      <div class="kc-pagination admin-pager">
        <el-pagination
          v-model:current-page="page"
          :page-size="PAGE_SIZE"
          :total="filtered.length"
          layout="total, prev, pager, next"
          hide-on-single-page
        />
      </div>
    </KcPanel>

    <el-dialog
      v-model="editorOpen"
      :title="form.userId ? '编辑用户' : '新建用户'"
      width="min(520px, 92vw)"
    >
      <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
        <div class="form-row">
          <el-form-item label="用户名" prop="username">
            <el-input v-model="form.username" maxlength="50" />
          </el-form-item>
          <el-form-item label="昵称">
            <el-input v-model="form.nickname" maxlength="50" />
          </el-form-item>
        </div>
        <el-form-item label="邮箱" prop="email">
          <el-input v-model="form.email" />
        </el-form-item>
        <el-form-item
          :label="form.userId ? '新密码（留空不修改）' : '密码'"
          prop="password"
        >
          <el-input
            v-model="form.password"
            type="password"
            show-password
            autocomplete="new-password"
          />
        </el-form-item>
        <el-form-item label="头像地址">
          <el-input v-model="form.avatarUrl" placeholder="https://…（可选）" />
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
import { computed, onMounted, reactive, ref, watch } from "vue";
import {
  ElMessage,
  ElMessageBox,
  type FormInstance,
  type FormRules,
} from "element-plus";
import {
  Calendar,
  Download,
  Plus,
  Search,
  User,
  UserFilled,
} from "@element-plus/icons-vue";
import KcPanel from "@/components/ui/KcPanel.vue";
import KcStat from "@/components/ui/KcStat.vue";
import KcAvatar from "@/components/ui/KcAvatar.vue";
import JwtService from "@/core/services/JwtService";
import { saveBlob } from "@/core/helpers/download";
import {
  ROLES,
  createUser,
  deleteUser,
  exportUsers,
  getRoles,
  getUsers,
  setRole,
  updateUser,
  type ManagedUser,
  type UserRole,
} from "@/api/admin";
import { formatDate, formatRelative } from "@/core/helpers/format";

const PAGE_SIZE = 15;
const myId = Number(JwtService.getUserId());
const users = ref<ManagedUser[]>([]);
const roles = ref(new Map<number, number>());
const loading = ref(true);
const keyword = ref("");
const page = ref(1);

const roleOf = (id?: number) => (id != null ? roles.value.get(id) ?? 0 : 0);
const adminCount = computed(
  () => users.value.filter((u) => roleOf(u.userId) === 1).length
);
const recentCount = computed(() => {
  const since = Date.now() - 30 * 86_400_000;
  return users.value.filter(
    (u) => u.registerTime && new Date(u.registerTime).getTime() >= since
  ).length;
});
const filtered = computed(() => {
  const k = keyword.value.trim().toLowerCase();
  return users.value.filter(
    (u) =>
      !k ||
      [u.username, u.nickname, u.email].some((v) =>
        (v ?? "").toLowerCase().includes(k)
      )
  );
});
const paged = computed(() =>
  filtered.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE)
);
watch(keyword, () => (page.value = 1));

async function load() {
  loading.value = true;
  try {
    const [u, r] = await Promise.all([
      getUsers(),
      getRoles().catch(() => [] as UserRole[]),
    ]);
    users.value = u;
    roles.value = new Map(r.map((x): [number, number] => [x.userId, x.roleId]));
  } catch {
    ElMessage.error("加载用户失败");
  } finally {
    loading.value = false;
  }
}

async function changeRole(u: ManagedUser, roleId: number) {
  if (u.userId == null) return;
  const label = ROLES.find((r) => r.value === roleId)?.label;
  const ok = await ElMessageBox.confirm(
    `把「${u.username}」设为${label}？`,
    "修改角色",
    {
      type: "warning",
      confirmButtonText: "确定",
      cancelButtonText: "取消",
    }
  ).catch(() => false);
  if (!ok) return;
  try {
    await setRole(u.userId, roleId);
    roles.value = new Map(roles.value).set(u.userId, roleId);
    ElMessage.success("角色已更新，对方重新登录后生效");
  } catch {
    ElMessage.error("修改失败");
  }
}

async function remove(u: ManagedUser) {
  const ok = await ElMessageBox.confirm(
    `删除用户「${u.username}」？此操作不可恢复。`,
    "删除用户",
    {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    }
  ).catch(() => false);
  if (!ok || u.userId == null) return;
  try {
    await deleteUser(u.userId);
    users.value = users.value.filter((x) => x.userId !== u.userId);
    ElMessage.success("已删除");
  } catch {
    ElMessage.error("删除失败");
  }
}

async function exportFile() {
  try {
    saveBlob(await exportUsers(), "users.txt");
  } catch {
    ElMessage.error("导出失败");
  }
}

// ---------- 编辑 ----------

const editorOpen = ref(false);
const saving = ref(false);
const formRef = ref<FormInstance>();
const blank = (): ManagedUser => ({
  username: "",
  email: "",
  nickname: "",
  avatarUrl: "",
  password: "",
});
const form = reactive<ManagedUser>(blank());
const rules: FormRules = {
  username: [
    {
      required: true,
      whitespace: true,
      message: "请填写用户名",
      trigger: "blur",
    },
  ],
  email: [
    { required: true, message: "请填写邮箱", trigger: "blur" },
    { type: "email", message: "邮箱格式不对", trigger: "blur" },
  ],
  password: [
    {
      // 编辑时可以留空（不修改），但填了就要满 6 位
      validator: (_r, v, cb) =>
        (form.userId && !v) || (v && v.length >= 6)
          ? cb()
          : cb(new Error("密码至少 6 位")),
      trigger: "blur",
    },
  ],
};

function openEditor(u?: ManagedUser) {
  Object.assign(form, blank(), { userId: undefined }, u ?? {}, {
    password: "",
  });
  editorOpen.value = true;
  formRef.value?.clearValidate();
}

async function save() {
  if (!(await formRef.value?.validate().catch(() => false))) return;
  saving.value = true;
  try {
    // 只提交表单里的字段；密码留空时后端保留原密码
    const payload: ManagedUser = {
      userId: form.userId,
      username: form.username.trim(),
      email: form.email.trim(),
      nickname: form.nickname?.trim(),
      avatarUrl: form.avatarUrl?.trim(),
      password: form.password || undefined,
    };
    if (form.userId) await updateUser(payload);
    else await createUser(payload);
    editorOpen.value = false;
    ElMessage.success("已保存");
    await load();
  } catch {
    ElMessage.error("保存失败，用户名或邮箱可能已被占用");
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
.user-cell {
  display: flex;
  align-items: center;
  gap: 10px;

  div {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }

  span {
    font-size: 12px;
    color: var(--kc-text-faint);
  }
}

.admin-pager {
  padding: 0 16px 16px;
}

.form-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

// 手机宽度下两列太窄，改成一列
@media (max-width: 767px) {
  .form-row {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
</style>
