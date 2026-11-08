import {
  createRouter,
  createWebHistory,
  type RouteRecordRaw,
} from "vue-router";
import { useAuthStore } from "@/stores/auth";

// meta.pageTitle：顶栏标题和浏览器标签页标题
// meta.parent：子页面在标题前显示的上级链接
// meta.admin：只有管理员能进，其他人跳回 Dashboard
const appRoutes: RouteRecordRaw[] = [
  {
    path: "/dashboard",
    name: "dashboard",
    component: () => import("@/views/dashboard/DashboardPage.vue"),
    meta: { pageTitle: "Dashboard" },
  },

  // 交易
  {
    path: "/trade",
    name: "trade",
    component: () => import("@/views/trade/TradePage.vue"),
    meta: { pageTitle: "行情交易" },
  },
  {
    path: "/portfolio",
    name: "portfolio",
    component: () => import("@/views/trade/PortfolioPage.vue"),
    meta: { pageTitle: "持仓与订单" },
  },
  {
    path: "/watchlist",
    name: "watchlist",
    component: () => import("@/views/trade/WatchlistPage.vue"),
    meta: { pageTitle: "自选股" },
  },
  {
    path: "/market",
    name: "market",
    component: () => import("@/views/trade/MarketHistoryPage.vue"),
    meta: { pageTitle: "历史行情" },
  },

  // 智能助手
  {
    path: "/assistant",
    name: "assistant",
    component: () => import("@/views/assistant/AssistantPage.vue"),
    meta: { pageTitle: "AI 助手" },
  },
  {
    path: "/memory",
    name: "memory",
    component: () => import("@/views/assistant/MemoryPage.vue"),
    meta: { pageTitle: "助手记忆" },
  },

  // 资讯与社区
  {
    path: "/news",
    name: "news",
    component: () => import("@/views/news/NewsPage.vue"),
    meta: { pageTitle: "新闻资讯" },
  },
  {
    path: "/forum",
    name: "forum",
    component: () => import("@/views/forum/ForumPage.vue"),
    meta: { pageTitle: "社区" },
  },
  {
    path: "/forum/new",
    name: "forum-new",
    component: () => import("@/views/forum/PostEditorPage.vue"),
    meta: { pageTitle: "发布帖子", parent: { title: "社区", to: "/forum" } },
  },
  {
    path: "/forum/post/:id",
    name: "forum-post",
    component: () => import("@/views/forum/PostPage.vue"),
    props: true,
    meta: { pageTitle: "帖子详情", parent: { title: "社区", to: "/forum" } },
  },
  {
    path: "/messages",
    name: "messages",
    component: () => import("@/views/messages/MessagesPage.vue"),
    meta: { pageTitle: "私信" },
  },

  // 个人
  {
    path: "/notifications",
    name: "notifications",
    component: () => import("@/views/notifications/NotificationsPage.vue"),
    meta: { pageTitle: "通知中心" },
  },
  {
    path: "/todos",
    name: "todos",
    component: () => import("@/views/personal/TodosPage.vue"),
    meta: { pageTitle: "待办" },
  },
  {
    path: "/notes",
    name: "notes",
    component: () => import("@/views/personal/NotesPage.vue"),
    meta: { pageTitle: "笔记" },
  },
  {
    path: "/weather",
    name: "weather",
    component: () => import("@/views/personal/WeatherPage.vue"),
    meta: { pageTitle: "天气" },
  },
  {
    path: "/feedback",
    name: "feedback",
    component: () => import("@/views/personal/FeedbackPage.vue"),
    meta: { pageTitle: "意见反馈" },
  },

  // 管理
  {
    path: "/admin/users",
    name: "admin-users",
    component: () => import("@/views/admin/UsersPage.vue"),
    meta: { pageTitle: "用户与权限", admin: true },
  },
  {
    path: "/admin/feedback",
    name: "admin-feedback",
    component: () => import("@/views/admin/FeedbackAdminPage.vue"),
    meta: { pageTitle: "反馈处理", admin: true },
  },
  {
    path: "/admin/news-sources",
    name: "admin-news-sources",
    component: () => import("@/views/admin/NewsSourcesPage.vue"),
    meta: { pageTitle: "资讯源", admin: true },
  },
];

// 改版前的地址：收藏夹、旧链接继续可用，带着查询参数跳到新页面
type LegacyTarget = string | { path: string; query: Record<string, string> };
const legacyRedirects: Record<string, LegacyTarget> = {
  "/financial/table": "/trade",
  "/financial/predict": "/trade",
  "/financial/ai-chat": "/assistant",
  "/financial/detail-query": "/market",
  "/financial/pick-stock": "/watchlist",
  "/financial/trade-record": "/portfolio",
  "/financial/feedback": "/feedback",
  "/financial/feedback-manage": "/feedback",
  "/news/articles": "/news",
  "/news/sources": "/admin/news-sources",
  "/news/fetch-logs": "/admin/news-sources",
  "/tools/weather": "/weather",
  "/tools/todo": "/todos",
  "/tools/users": "/notes",
  "/tools/userrole": "/admin/users",
  "/tools/usermanage": "/admin/users",
  "/chat/main": "/messages",
  "/chat/friendCheck": "/messages",
  "/forum/list": "/forum",
  "/forum/create": "/forum/new",
  "/forum/user-posts": { path: "/forum", query: { mine: "1" } },
};

const routes: RouteRecordRaw[] = [
  {
    path: "/",
    redirect: "/dashboard",
    component: () => import("@/layouts/AppLayout.vue"),
    meta: { middleware: "auth" },
    children: appRoutes,
  },
  ...Object.entries(legacyRedirects).map(
    ([from, to]): RouteRecordRaw => ({
      path: from,
      redirect: (r) =>
        typeof to === "string"
          ? { path: to, query: r.query }
          : { path: to.path, query: { ...r.query, ...to.query } },
    })
  ),

  // 登录、注册
  {
    path: "/",
    component: () => import("@/layouts/AuthLayout.vue"),
    children: [
      {
        path: "/sign-in",
        name: "sign-in",
        component: () => import("@/views/auth/SignIn.vue"),
        meta: { pageTitle: "登录" },
      },
      {
        path: "/sign-up",
        name: "sign-up",
        component: () => import("@/views/auth/SignUp.vue"),
        meta: { pageTitle: "注册" },
      },
    ],
  },

  // 错误页
  {
    path: "/",
    component: () => import("@/layouts/SystemLayout.vue"),
    children: [
      {
        path: "/404",
        name: "404",
        component: () => import("@/views/errors/Error404.vue"),
        meta: { pageTitle: "页面不存在" },
      },
      {
        path: "/500",
        name: "500",
        component: () => import("@/views/errors/Error500.vue"),
        meta: { pageTitle: "服务器错误" },
      },
    ],
  },

  { path: "/:pathMatch(.*)*", redirect: "/404" },
];

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
  scrollBehavior(to, from, saved) {
    if (saved) return saved;
    if (to.hash) return { el: to.hash, top: 80, behavior: "smooth" };
    // 同一页面只改查询参数（切换股票、标签页）时不滚动
    if (to.path === from.path) return false;
    return { top: 0 };
  },
});

router.beforeEach((to) => {
  const authStore = useAuthStore();

  document.title = `${to.meta.pageTitle || "页面"} - ${
    import.meta.env.VITE_APP_NAME
  }`;

  authStore.verifyAuth();

  if (to.matched.some((r) => r.meta.middleware === "auth")) {
    if (!authStore.isAuthenticated) {
      // 登录后回到原来要去的页面
      return { name: "sign-in", query: { redirect: to.fullPath } };
    }
    if (to.meta.admin && !authStore.user.admin) {
      return { name: "dashboard" };
    }
  }
  return true;
});

router.onError((error) => {
  console.error("路由错误:", error);
});

export default router;
