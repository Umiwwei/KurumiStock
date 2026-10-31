import { ref } from "vue";
import { defineStore } from "pinia";
import ApiService from "@/core/services/ApiService";
import JwtService from "@/core/services/JwtService";

/** 登录、注册、校验令牌接口返回的当前用户（后端 LoginResponse） */
export interface User {
  name: string;
  surname: string;
  email: string;
  api_token: string;
  user_id: number;
  admin?: boolean;
}

export interface LoginCredentials {
  email: string;
  password: string;
}

export interface RegisterPayload {
  username: string;
  email: string;
  password: string;
}

/** 没有响应说明请求没发出去或没收到回复（断网、后端没起），不要误报成账号问题 */
function failureMessage(
  response: { data?: { message?: string } } | undefined,
  fallback: string
): string {
  if (!response) return "网络异常，请稍后重试";
  return response.data?.message || fallback;
}

export const useAuthStore = defineStore("auth", () => {
  const errors = ref({});
  const user = ref<User>(loadUser() || ({} as User));
  const isAuthenticated = ref(!!JwtService.getToken());

  function setAuth(authUser: User) {
    saveUser(authUser);
    isAuthenticated.value = true;
    user.value = authUser;
    errors.value = {};
    JwtService.saveToken(user.value.api_token);
  }

  function setError(error: any) {
    errors.value = { ...error };
  }

  function saveUser(user: object) {
    localStorage.setItem("user", JSON.stringify(user));
  }

  function loadUser(): User {
    const user = localStorage.getItem("user");
    return user ? JSON.parse(user) : null;
  }

  function purgeAuth() {
    isAuthenticated.value = false;
    user.value = {} as User;
    errors.value = [];
    JwtService.destroyToken();
  }

  function login(credentials: LoginCredentials) {
    return ApiService.post("/login", credentials)
      .then(({ data }) => {
        setAuth(data);
      })
      .catch(({ response }) => {
        setError({ login: failureMessage(response, "邮箱或密码错误") });
      });
  }

  function logout() {
    purgeAuth();
  }

  function register(credentials: RegisterPayload) {
    return ApiService.post("/register", credentials)
      .then(({ data }) => {
        setAuth(data);
      })
      .catch(({ response }) => {
        setError({ register: failureMessage(response, "注册失败") });
      });
  }

  function verifyAuth() {
    if (JwtService.getToken()) {
      ApiService.setHeader();
      ApiService.post("/verify_token", {})
        .then(({ data }) => {
          setAuth(data);
        })
        .catch(({ response }) => {
          if (response?.status === 401) {
            purgeAuth();
          }
        });
    } else {
      purgeAuth();
    }
  }

  return {
    errors,
    user,
    isAuthenticated,
    login,
    logout,
    register,
    verifyAuth,
  };
});
