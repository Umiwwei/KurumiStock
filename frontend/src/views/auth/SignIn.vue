<template>
  <div class="kc-auth-form">
    <h1 class="kc-auth-form__title">登录</h1>
    <p class="kc-auth-form__subtitle">欢迎回来，登录后继续你的模拟交易。</p>

    <el-alert
      v-if="demoAccount"
      type="info"
      :closable="false"
      class="kc-auth-form__hint"
    >
      本地演示账号：<b>{{ demoAccount.email }}</b> /
      <b>{{ demoAccount.password }}</b>
      <el-button link type="primary" @click="fillDemo">一键填入</el-button>
    </el-alert>

    <el-alert
      v-if="errorMessage"
      type="error"
      :title="errorMessage"
      show-icon
      :closable="false"
      class="kc-auth-form__hint"
    />

    <el-form
      ref="formRef"
      :model="form"
      :rules="rules"
      label-position="top"
      size="large"
      @submit.prevent="submit"
    >
      <el-form-item label="邮箱" prop="email">
        <el-input
          v-model="form.email"
          name="email"
          autocomplete="username"
          placeholder="you@example.com"
        />
      </el-form-item>
      <el-form-item label="密码" prop="password">
        <el-input
          v-model="form.password"
          type="password"
          name="password"
          autocomplete="current-password"
          show-password
          placeholder="请输入密码"
        />
      </el-form-item>
      <p class="kc-auth-form__note">忘记密码请联系管理员重置。</p>
      <el-button
        type="primary"
        native-type="submit"
        :loading="submitting"
        class="kc-auth-form__submit"
      >
        登录
      </el-button>
    </el-form>

    <p class="kc-auth-form__switch">
      还没有账号？<router-link :to="{ name: 'sign-up', query: route.query }"
        >注册</router-link
      >
    </p>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { useAuthStore } from "@/stores/auth";
import { safeRedirect } from "@/core/helpers/redirect";

const store = useAuthStore();
const router = useRouter();
const route = useRoute();
// 开发环境 dev profile 自带的演示账号。写成 import.meta.env.DEV 的条件表达式，
// 生产构建时整段会被当成死代码删掉，账号密码不会进入打包产物
const demoAccount = import.meta.env.DEV
  ? { email: "demo@kurumi.local", password: "demo123" }
  : null;

const formRef = ref<FormInstance>();
const form = reactive({ email: "", password: "" });
const submitting = ref(false);
const errorMessage = ref("");

const rules: FormRules = {
  email: [
    { required: true, message: "请输入邮箱", trigger: "blur" },
    { type: "email", message: "邮箱格式不对", trigger: "blur" },
  ],
  password: [{ required: true, message: "请输入密码", trigger: "blur" }],
};

function fillDemo() {
  if (!demoAccount) return;
  form.email = demoAccount.email;
  form.password = demoAccount.password;
}

async function submit() {
  if (!(await formRef.value?.validate().catch(() => false))) return;
  submitting.value = true;
  errorMessage.value = "";
  store.logout();
  await store.login({ email: form.email.trim(), password: form.password });
  submitting.value = false;

  const errors = Object.values(store.errors) as string[];
  if (errors.length) {
    errorMessage.value = errors[0];
    return;
  }
  ElMessage.success("登录成功");
  router.push(safeRedirect(route.query.redirect));
}
</script>

<style scoped lang="scss">
@use "@/styles/auth-form";
</style>
