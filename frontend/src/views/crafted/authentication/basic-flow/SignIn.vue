<template>
  <!--begin::Wrapper-->
  <div class="w-lg-500px p-10">
    <!--begin::Form-->
    <VForm
        class="form w-100"
        id="kt_login_signin_form"
        @submit="onSubmitLogin"
        :validation-schema="login"
        :initial-values="{ email: 'admin@demo.com', password: 'demo' }"
    >
      <!--begin::Heading-->
      <div class="text-center mb-10">
        <h1 class="text-gray-900 mb-3">Sign In</h1>
      </div>
      <!--end::Heading-->

      <div class="mb-10 bg-light-info p-8 rounded">
        <div class="text-info">
          Use account <strong>admin@demo.com</strong> and password <strong>demo</strong> to continue.
        </div>
      </div>

      <!-- Input groups -->
      <div class="fv-row mb-10">
        <label class="form-label fs-6 fw-bold text-gray-900">Email</label>
        <Field
            tabindex="1"
            class="form-control form-control-lg form-control-solid"
            type="text"
            name="email"
            autocomplete="off"
        />
        <div class="fv-plugins-message-container">
          <div class="fv-help-block">
            <ErrorMessage name="email" />
          </div>
        </div>
      </div>

      <div class="fv-row mb-10">
        <div class="d-flex flex-stack mb-2">
          <label class="form-label fw-bold text-gray-900 fs-6 mb-0">Password</label>
          <router-link to="/password-reset" class="link-primary fs-6 fw-bold">
            Forgot Password ?
          </router-link>
        </div>
        <Field
            tabindex="2"
            class="form-control form-control-lg form-control-solid"
            type="password"
            name="password"
            autocomplete="off"
        />
        <div class="fv-plugins-message-container">
          <div class="fv-help-block">
            <ErrorMessage name="password" />
          </div>
        </div>
      </div>

      <!-- Actions -->
      <div class="text-center">
        <button
            tabindex="3"
            type="submit"
            ref="submitButton"
            id="kt_sign_in_submit"
            class="btn btn-lg btn-primary w-100 mb-5"
        >
          <span class="indicator-label"> Continue </span>
          <span class="indicator-progress">
            Please wait...
            <span class="spinner-border spinner-border-sm align-middle ms-2"></span>
          </span>
        </button>

        <div class="text-center text-muted text-uppercase fw-bold mb-5">or</div>

        <div class="text-gray-500 fw-semibold fs-4">
          New Here?
          <button type="button" @click="showRegisterModal = true" class="link-primary fw-bold border-0 bg-transparent">
            Create an Account
          </button>
        </div>
      </div>
    </VForm>
    <!--end::Form-->

    <!-- Register Modal -->
    <div v-if="showRegisterModal" class="modal">
      <div class="modal-content">
        <span class="close" @click="showRegisterModal = false">&times;</span>
        <h2>Register</h2>
        <VForm
            @submit="onSubmitRegister"
            :validation-schema="registerSchema"
            :initial-values="{ username: '', userId: '', email: '', password: '' }"
        >
          <div class="mb-3">
            <label class="form-label">Username</label>
            <Field name="username" type="text" class="form-control" />
            <ErrorMessage name="username" class="text-danger" />
          </div>
          <div class="mb-3">
            <label class="form-label">User ID</label>
            <Field name="userId" type="text" class="form-control" />
            <ErrorMessage name="userId" class="text-danger" />
          </div>
          <div class="mb-3">
            <label class="form-label">Email</label>
            <Field name="email" type="text" class="form-control" />
            <ErrorMessage name="email" class="text-danger" />
          </div>
          <div class="mb-3">
            <label class="form-label">Password</label>
            <Field name="password" type="password" class="form-control" />
            <ErrorMessage name="password" class="text-danger" />
          </div>
          <button type="submit" class="btn btn-primary w-100">Register</button>
        </VForm>
      </div>
    </div>
  </div>
  <!--end::Wrapper-->
</template>

<script lang="ts">
import { defineComponent, ref } from "vue";
import { ErrorMessage, Field, Form as VForm } from "vee-validate";
import * as Yup from "yup";
import axios from "axios";
import Swal from "sweetalert2/dist/sweetalert2.js";
import { useAuthStore, type User } from "@/stores/auth";
import { useRouter } from "vue-router";

export default defineComponent({
  name: "sign-in",
  components: { Field, VForm, ErrorMessage },
  setup() {
    const showRegisterModal = ref(false);
    const store = useAuthStore();
    const router = useRouter();
    const submitButton = ref<HTMLButtonElement | null>(null);

    // Login form validation schema
    const login = Yup.object().shape({
      email: Yup.string().email().required().label("Email"),
      password: Yup.string().min(4).required().label("Password"),
    });

    // Register form validation schema
    const registerSchema = Yup.object().shape({
      username: Yup.string().required().label("Username"),
      userId: Yup.string().required().label("User ID"),
      email: Yup.string().email().matches(/^[a-zA-Z0-9._%+-]+@163\.com$/, "Email must be a valid 163.com email").required().label("Email"),
      password: Yup.string().min(4).required().label("Password"),
    });

    // Login form submit function
    const onSubmitLogin = async (values: any) => {
      values = values as User;
      store.logout();
      if (submitButton.value) {
        submitButton.value.disabled = true;
        submitButton.value.setAttribute("data-kt-indicator", "on");
      }

      await store.login(values);
      const error = Object.values(store.errors);

      if (error.length === 0) {
        Swal.fire({
          text: "You have successfully logged in!",
          icon: "success",
          buttonsStyling: false,
          confirmButtonText: "Ok, got it!",
        }).then(() => {
          router.push({ name: "dashboard" });
        });
      } else {
        Swal.fire({
          text: error[0] as string,
          icon: "error",
          buttonsStyling: false,
          confirmButtonText: "Try again!",
        }).then(() => {
          // store.errors = {};
        });
      }

      submitButton.value?.removeAttribute("data-kt-indicator");
      submitButton.value!.disabled = false;
    };

    // Register form submit function
    const onSubmitRegister = async (values: any) => {
      try {
        // Prevent form from submitting by returning false
        const response = await axios.post("/api/v1/user-management", values);
        await Swal.fire({
          text: "Registration successful! Please check your email to verify your account.",
          icon: "success",
          confirmButtonText: "Ok",
        });
        showRegisterModal.value = false; // Close modal after success
      } catch (error) {
        await Swal.fire({
          text: "Registration failed. Please try again.",
          icon: "error",
          confirmButtonText: "Try again",
        });
      }
    };

    return {
      showRegisterModal,
      login,
      registerSchema,
      onSubmitLogin,
      onSubmitRegister,
      submitButton,
    };
  },
});
</script>

<style scoped>
.modal {
  display: flex;
  justify-content: center;
  align-items: center;
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.5);
  z-index: 1050;
}

.modal-content {
  background: white;
  padding: 20px;
  border-radius: 5px;
  width: 400px;
  max-width: 90%;
}

.close {
  color: #aaa;
  float: right;
  font-size: 28px;
  font-weight: bold;
  cursor: pointer;
  border: none;
  background: none;
  padding: 0;
}

.close:hover,
.close:focus {
  color: black;
  text-decoration: none;
}
</style>