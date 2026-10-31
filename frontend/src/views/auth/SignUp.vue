<template>
  <div class="kc-auth-form">
    <h1 class="kc-auth-form__title">注册</h1>
    <p class="kc-auth-form__subtitle">注册后会自动登录，并获得一笔模拟资金。</p>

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
      <el-form-item label="用户名" prop="username">
        <el-input
          v-model="form.username"
          name="username"
          autocomplete="nickname"
          placeholder="在社区和聊天里显示的名字"
        />
      </el-form-item>
      <el-form-item label="邮箱" prop="email">
        <el-input
          v-model="form.email"
          name="email"
          autocomplete="email"
          placeholder="用于登录"
        />
      </el-form-item>
      <el-form-item label="密码" prop="password">
        <el-input
          v-model="form.password"
          type="password"
          name="password"
          autocomplete="new-password"
          show-password
          placeholder="至少 8 位"
        />
      </el-form-item>
      <el-form-item label="确认密码" prop="confirm">
        <el-input
          v-model="form.confirm"
          type="password"
          name="confirm"
          autocomplete="new-password"
          show-password
          placeholder="再输入一次密码"
        />
      </el-form-item>
      <el-button
        type="primary"
        native-type="submit"
        :loading="submitting"
        class="kc-auth-form__submit"
      >
        注册并登录
      </el-button>
    </el-form>

    <p class="kc-auth-form__switch">
      已有账号？<router-link :to="{ name: 'sign-in', query: route.query }"
        >登录</router-link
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

const formRef = ref<FormInstance>();
const form = reactive({ username: "", email: "", password: "", confirm: "" });
const submitting = ref(false);
const errorMessage = ref("");

// 规则和后端 AuthService.register 一致：用户名、邮箱必填，密码至少 8 位
const rules: FormRules = {
  username: [
    {
      required: true,
      whitespace: true,
      message: "请输入用户名",
      trigger: "blur",
    },
  ],
  email: [
    { required: true, message: "请输入邮箱", trigger: "blur" },
    { type: "email", message: "邮箱格式不对", trigger: "blur" },
  ],
  password: [
    { required: true, message: "请输入密码", trigger: "blur" },
    { min: 8, message: "密码至少 8 位", trigger: "blur" },
  ],
  confirm: [
    { required: true, message: "请再输入一次密码", trigger: "blur" },
    {
      validator: (_rule, value, callback) =>
        value === form.password
          ? callback()
          : callback(new Error("两次输入的密码不一致")),
      trigger: "blur",
    },
  ],
};

async function submit() {
  if (!(await formRef.value?.validate().catch(() => false))) return;
  submitting.value = true;
  errorMessage.value = "";
  store.logout();
  await store.register({
    username: form.username.trim(),
    email: form.email.trim(),
    password: form.password,
  });
  submitting.value = false;

  const errors = Object.values(store.errors) as string[];
  if (errors.length) {
    errorMessage.value = errors[0];
    return;
  }
  ElMessage.success("注册成功，已自动登录");
  router.push(safeRedirect(route.query.redirect));
}
</script>

<style scoped lang="scss">
@use "@/styles/auth-form";
</style>
