import {
  createRouter,
  createWebHistory,
  type RouteRecordRaw,
} from "vue-router";
import { useAuthStore } from "@/stores/auth";
import { useConfigStore } from "@/stores/config";

const routes: Array<RouteRecordRaw> = [
  {
    path: "/",
    redirect: "/dashboard",
    component: () => import("@/layouts/default-layout/DefaultLayout.vue"),
    meta: { middleware: "auth" },
    children: [
      // 仪表盘
      {
        path: "/dashboard",
        name: "dashboard",
        component: () => import("@/views/Dashboard.vue"),
        meta: { pageTitle: "驾驶舱", breadcrumbs: ["用户重要信息"] },
      },

      // 金融模块
      {
        path: "/financial",
        name: "financial",
        redirect: "/financial/table",
        meta: { pageTitle: "金融交易", breadcrumbs: ["金融"] },
        children: [
          {
            path: "table",
            name: "financial-table",
            component: () => import("@/views/crafted/finance/Table.vue"),
            meta: { pageTitle: "数据仓库", breadcrumbs: ["金融", "数据仓库"] },
          },
          {
            path: "ai-chat",
            name: "financial-ai-chat",
            component: () => import("@/views/crafted/Financial/Chat.vue"),
            meta: { pageTitle: "AI客服", breadcrumbs: ["金融", "AI客服"] },
          },
          {
            path: "predict",
            name: "financial-predict",
            component: () => import("@/views/crafted/finance/predict.vue"),
            meta: { pageTitle: "股票预测", breadcrumbs: ["金融", "股票预测"] },
          },
          {
            path: "detail-query",
            name: "financial-detail-query",
            component: () => import("@/views/crafted/finance/DetailQuery.vue"),
            meta: { pageTitle: "高级查询", breadcrumbs: ["金融", "高级查询"] },
          },
          {
            path: "pick-stock",
            name: "financial-pick-stock",
            component: () => import("@/views/crafted/Financial/PickStockManagement.vue"),
            meta: { pageTitle: "自选管理", breadcrumbs: ["金融", "自选"] },
          },
          {
            path: "feedback",
            name: "financial-feedback",
            component: () => import("@/views/crafted/Financial/Feedback.vue"),
            meta: { pageTitle: "投诉反馈", breadcrumbs: ["金融", "反馈"] },
          },
          {
            path: "feedback-manage",
            name: "financial-feedback-manage",
            component: () => import("@/views/crafted/Financial/FeedbackManagement.vue"),
            meta: { pageTitle: "投诉反馈管理", breadcrumbs: ["金融", "反馈"] },
          },
          {
            path: "trade-record",
            name: "financial-trade-record",
            component: () => import("@/views/crafted/Financial/TradeRecordManagement.vue"),
            meta: { pageTitle: "交易记录", breadcrumbs: ["金融", "交易记录"] },
          },
        ],
      },

      // 新闻模块
      {
        path: "/news",
        name: "news",
        redirect: "/news/sources",
        meta: { pageTitle: "新闻", breadcrumbs: ["新闻"] },
        children: [
          {
            path: "sources",
            name: "news-sources",
            component: () => import("@/views/news/RssSourcesListing.vue"),
            meta: { pageTitle: "RSS源列表", breadcrumbs: ["新闻", "RSS源"] },
          },
          {
            path: "fetch-logs",
            name: "news-fetch-logs",
            component: () => import("@/views/news/RssFetchLogsListing.vue"),
            meta: { pageTitle: "获取记录", breadcrumbs: ["新闻", "获取记录"] },
          },
          {
            path: "articles",
            name: "news-articles",
            component: () => import("@/views/news/RssArticlesListing.vue"),
            meta: { pageTitle: "文章列表", breadcrumbs: ["新闻", "文章"] },
          },
        ],
      },

      // 工具模块
      {
        path: "/tools",
        name: "tools",
        redirect: "/tools/weather",
        meta: { pageTitle: "工具", breadcrumbs: ["工具"] },
        children: [
          {
            path: "weather",
            name: "tools-weather",
            component: () => import("@/views/Weather/weather.vue"),
            meta: { pageTitle: "天气", breadcrumbs: ["工具", "天气"] },
          },
          {
            path: "todo",
            name: "tools-todo",
            component: () => import("@/views/project_todo/TodoList.vue"),
            meta: { pageTitle: "待办事项", breadcrumbs: ["工具", "待办"] },
          },
          {
            path:"users",
            name:"tools-users",
            component:()=>import("@/views/users/UserHomepage.vue"),
            meta:{
              pageTitle: "用户主页", breadcrumbs: ["工具","用户主页"],
            }
          },
          {
            path:"userrole",
            name:"tools-userroles",
            component:()=>import("@/views/users/UserRole.vue"),
            meta:{
              pageTitle: "用户权限管理", breadcrumbs: ["工具","用户权限管理"],
            }
          },
          {
            path:"usermanage",
            name:"tools-usermanage",
            component:()=>import("@/views/users/UserManagement.vue"),
            meta:{
              pageTitle: "用户管理", breadcrumbs: ["工具","用户管理"],
            }
          },


        ],
      },

      // 聊天模块
      {
        path:"/chat/main",
        name:"financial-chat",
        component:()=>import("@/views/chat/Chat.vue"),
        meta:{
          pageTitle: "聊天界面", breadcrumbs: ["聊天", "主界面"]
        }
      },
      {
        path:"/chat/friendCheck",
        name:"financial-chat-check",
        component:()=>import("@/views/chat/ChatFriendCheck.vue"),
        meta:{
          pageTitle: "好友申请界面",
          breadcrumbs: ["HASACI","金融交易子模块"],
        }
      },

      // 论坛模块
      {
        path: "/forum",
        name: "forum",
        redirect: "/forum/list",
        meta: { pageTitle: "社区论坛", breadcrumbs: ["论坛"] },
        children: [
          {
            path: 'list',
            name: 'forum-list',
            component: () => import('@/views/forum/ForumList.vue'),
            meta: {
              pageTitle: '论坛列表',
              breadcrumbs: ['论坛', '列表']
            }
          },
          {
            path: 'create',
            name: 'forum-create',
            component: () => import('@/views/forum/ForumCreate.vue'),
            meta: {
              pageTitle: '创建帖子',
              breadcrumbs: ['论坛', '创建']
            }
          },
          {
            path: 'user-posts',
            name: 'forum-user-posts',
            component: () => import('@/views/forum/UserPosts.vue'),
            meta: {
              pageTitle: '我的帖子',
              breadcrumbs: ['论坛', '我的帖子']
            }
          },
          {
            path: 'post/:id',
            name: 'forum-post-detail',
            component: () => import('@/views/forum/PostDetail.vue'),
            meta: {
              pageTitle: '帖子详情',
              breadcrumbs: ['论坛', '详情']
            }
          }
        ]
      },

      // 认证与账户相关
      {
        path: "/account",
        name: "account",
        redirect: "/account/profile",
        meta: { pageTitle: "账户", breadcrumbs: ["账户"] },
        children: [
          {
            path: "profile",
            name: "account-profile",
            component: () => import("@/components/page-layouts/Profile.vue"),
            meta: { pageTitle: "个人资料", breadcrumbs: ["账户", "资料"] },
            children: [
              {
                path: "overview",
                name: "profile-overview",
                component: () => import("@/views/crafted/pages/profile/Overview.vue"),
                meta: { pageTitle: "概览", breadcrumbs: ["账户", "资料", "概览"] },
              },
              {
                path: "projects",
                name: "profile-projects",
                component: () => import("@/views/crafted/pages/profile/Projects.vue"),
                meta: { pageTitle: "项目", breadcrumbs: ["账户", "资料", "项目"] },
              },
            ],
          },
          {
            path: "settings",
            name: "account-settings",
            component: () => import("@/views/crafted/account/Settings.vue"),
            meta: { pageTitle: "设置", breadcrumbs: ["账户", "设置"] },
          },
        ],
      },
    ],
  },

  // 认证路由
  {
    path: "/",
    component: () => import("@/layouts/AuthLayout.vue"),
    children: [
      {
        path: "/sign-in",
        name: "sign-in",
        component: () => import("@/views/crafted/authentication/basic-flow/SignIn.vue"),
        meta: { pageTitle: "登录" },
      },
      {
        path: "/sign-up",
        name: "sign-up",
        component: () => import("@/views/crafted/authentication/basic-flow/SignUp.vue"),
        meta: { pageTitle: "注册" },
      },
      {
        path: "/password-reset",
        name: "password-reset",
        component: () => import("@/views/crafted/authentication/basic-flow/PasswordReset.vue"),
        meta: { pageTitle: "密码重置" },
      },
    ],
  },

  // 系统错误页面
  {
    path: "/",
    component: () => import("@/layouts/SystemLayout.vue"),
    children: [
      {
        path: "/404",
        name: "404",
        component: () => import("@/views/crafted/authentication/Error404.vue"),
        meta: { pageTitle: "页面不存在" },
      },
      {
        path: "/500",
        name: "500",
        component: () => import("@/views/crafted/authentication/Error500.vue"),
        meta: { pageTitle: "服务器错误" },
      },
    ],
  },

  // 通配符路由，重定向到404
  {
    path: "/:pathMatch(.*)*",
    redirect: "/404",
  },
];

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
  scrollBehavior(to) {
    // 如果路由有哈希值，滚动到指定ID的section；否则滚动到页面顶部
    if (to.hash) {
      return {
        el: to.hash,
        top: 80,
        behavior: "smooth",
      };
    } else {
      return {
        top: 0,
        left: 0,
        behavior: "smooth",
      };
    }
  },
});

// 全局路由守卫
router.beforeEach((to, from, next) => {
  const authStore = useAuthStore();
  const configStore = useConfigStore();

  // 更新页面标题
  document.title = `${to.meta.pageTitle || '页面'} - ${import.meta.env.VITE_APP_NAME}`;

  // 重置布局配置
  configStore.resetLayoutConfig();

  // 验证认证状态
  authStore.verifyAuth();

  // 路由访问权限控制
  if (to.meta.middleware === "auth") {
    if (authStore.isAuthenticated) {
      next();
    } else {
      // 未认证，重定向到登录页
      next({ name: "sign-in" });
    }
  } else {
    // 公共路由直接放行
    next();
  }
});

// 路由错误处理
router.onError((error) => {
  console.error('路由错误:', error);
  // 可以添加全局错误处理逻辑
});

export default router;