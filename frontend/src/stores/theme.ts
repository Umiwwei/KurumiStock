import { computed, ref } from "vue";
import { defineStore } from "pinia";

export type ThemeMode = "light" | "dark" | "system";

// index.html 里的首屏脚本也读这个键，改名时两处一起改
export const THEME_MODE_LS_KEY = "kurumi_theme_mode";

const media = window.matchMedia("(prefers-color-scheme: dark)");

function readStoredMode(): ThemeMode {
  try {
    const v = localStorage.getItem(THEME_MODE_LS_KEY);
    if (v === "light" || v === "dark" || v === "system") return v;
  } catch {
    // 隐私模式等情况下 localStorage 不可用，按跟随系统处理
  }
  return "system";
}

export const useThemeStore = defineStore("theme", () => {
  const mode = ref<ThemeMode>(readStoredMode());
  const systemDark = ref(media.matches);
  media.addEventListener("change", (e) => {
    systemDark.value = e.matches;
    apply();
  });

  /** 实际生效的明暗：跟随系统时取系统设置 */
  const resolved = computed<"light" | "dark">(() =>
    mode.value === "system" ? (systemDark.value ? "dark" : "light") : mode.value
  );

  function apply() {
    const root = document.documentElement;
    // Element Plus 的暗色变量挂在 html.dark 上
    root.classList.toggle("dark", resolved.value === "dark");
    // 还没迁移的页面仍然用 Bootstrap 的 data-bs-theme，页面迁移完后去掉
    root.setAttribute("data-bs-theme", resolved.value);
  }

  function setThemeMode(payload: ThemeMode) {
    mode.value = payload;
    try {
      localStorage.setItem(THEME_MODE_LS_KEY, payload);
    } catch {
      // 存不下就只在本次会话生效
    }
    apply();
  }

  return { mode, resolved, setThemeMode, apply };
});
