<template>
  <div class="kc-auth-form">
    <h1 class="kc-auth-form__title">登录</h1>
    <p class="kc-auth-form__subtitle">欢迎回来，登录后继续你的模拟交易。</p>

    <el-alert
      v-if="isDev"
      type="info"
      :closable="false"
      class="kc-auth-form__hint"
    >
      本地演示账号：<b>demo@kurumi.local</b> / <b>demo123</b>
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
      还没有账号？<router-link to="/sign-up">注册</router-link>
    </p>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { useAuthStore } from "@/stores/auth";

const store = useAuthStore();
const router = useRouter();
const route = useRoute();
const isDev = import.meta.env.DEV;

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
  form.email = "demo@kurumi.local";
  form.password = "demo123";
}

/** 只接受站内路径，防止 redirect 参数把人带到别的网站 */
function redirectTarget(): string {
  const r = route.query.redirect;
  return typeof r === "string" && r.startsWith("/") && !r.startsWith("//")
    ? r
    : "/dashboard";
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
  router.push(redirectTarget());
}
</script>

<style scoped lang="scss">
@use "@/styles/auth-form";
</style>
