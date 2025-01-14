import type { MenuItem } from "@/layouts/default-layout/config/types";

const MainMenuConfig: Array<MenuItem> = [
  {
    pages: [
      {
        heading: "驾驶舱",
        route: "/dashboard",
        keenthemesIcon: "element-11",
        bootstrapIcon: "bi-app-indicator",
      },
    ],
  },
  {
    heading: "金融交易",
    route: "/financial",
    pages: [
      {
        sectionTitle: "金融服务",
        route: "/financial",
        keenthemesIcon: "chart-line",
        bootstrapIcon: "bi-graph-up",
        sub: [
          {
            heading: "数据仓库",
            route: "/financial/table",
            keenthemesIcon: "document",
            bootstrapIcon: "bi-database",
          },
          {
            heading: "AI客服",
            route: "/financial/ai-chat",
            keenthemesIcon: "robot",
            bootstrapIcon: "bi-chat-dots",
          },

        ],
      },
      {
        sectionTitle: "交易管理",
        route: "/financial",
        keenthemesIcon: "wallet",
        bootstrapIcon: "bi-wallet2",
        sub: [
          {
            heading: "自选管理",
            route: "/financial/pick-stock",
            keenthemesIcon: "star",
            bootstrapIcon: "bi-star",
          },
          {
            heading: "交易记录",
            route: "/financial/trade-record",
            keenthemesIcon: "list",
            bootstrapIcon: "bi-list-ul",
          },
          {
            heading: "投诉反馈",
            route: "/financial/feedback",
            keenthemesIcon: "message",
            bootstrapIcon: "bi-chat-square-text",
          },
          {
            heading: "投诉反馈管理",
            route: "/financial/feedback-manage",
            keenthemesIcon: "message",
            bootstrapIcon: "bi-chat-square-text",
          },
        ],
      },
    ],
  },
  {
    heading: "新闻资讯",
    route: "/news",
    pages: [
      {
        sectionTitle: "RSS服务",
        route: "/news",
        keenthemesIcon: "rss",
        bootstrapIcon: "bi-rss",
        sub: [
          {
            heading: "RSS源列表",
            route: "/news/sources",
            keenthemesIcon: "list",
            bootstrapIcon: "bi-list",
          },
          {
            heading: "获取记录",
            route: "/news/fetch-logs",
            keenthemesIcon: "document-text",
            bootstrapIcon: "bi-list-check",
          },
          {
            heading: "文章列表",
            route: "/news/articles",
            keenthemesIcon: "document",
            bootstrapIcon: "bi-file-earmark-text",
          },
        ],
      },
    ],
  },
  {
    heading: "工具中心",
    route: "/tools",
    pages: [
      {
        sectionTitle: "实用工具",
        route: "/tools",
        keenthemesIcon: "setting",
        bootstrapIcon: "bi-tools",
        sub: [
          {
            heading: "天气查询",
            route: "/tools/weather",
            keenthemesIcon: "cloud",
            bootstrapIcon: "bi-cloud-sun",
          },
          {
            heading: "待办事项",
            route: "/tools/todo",
            keenthemesIcon: "check-square",
            bootstrapIcon: "bi-list-task",
          },
          {
            heading: "用户主页",
            route: "/tools/users",
            keenthemesIcon: "check-square",
            bootstrapIcon: "bi-list-task",
          },
          {
            heading: "用户权限管理",
            route: "/tools/userrole",
            keenthemesIcon: "check-square",
            bootstrapIcon: "bi-list-task",
          },
          {
            heading: "用户管理",
            route: "/tools/usermanage",
            keenthemesIcon: "check-square",
            bootstrapIcon: "bi-list-task",
          },
        ],
      },
    ],
  },
  {
    heading: "聊天服务",
    route: "/chat",
    pages: [
      {
        sectionTitle: "通讯",
        route: "/chat",
        keenthemesIcon: "message-text",
        bootstrapIcon: "bi-chat-dots",
        sub: [
          {
            heading: "聊天主界面",
            route: "/chat/main",
            keenthemesIcon: "chat",
            bootstrapIcon: "bi-chat",
          },
          {
            heading: "好友申请处理",
            route:"/chat/friendCheck"
          },
        ],
      },
    ],
  },
  {
    heading: "社区论坛",
    route: "/forum",
    pages: [
      {
        sectionTitle: "论坛服务",
        route: "/forum",
        keenthemesIcon: "message-text-2",
        bootstrapIcon: "bi-chat-square-text",
        sub: [
          {
            heading: "论坛列表",
            route: "/forum/list",
            keenthemesIcon: "list",
            bootstrapIcon: "bi-list-ul",
          },
          {
            heading: "创建帖子",
            route: "/forum/create",
            keenthemesIcon: "add-circle",
            bootstrapIcon: "bi-plus-circle",
          },
          {
            heading: "我的帖子",
            route: "/forum/user-posts",
            keenthemesIcon: "user",
            bootstrapIcon: "bi-person-lines-fill",
          },
        ],
      },
    ],
  },
  {
    heading: "账户中心",
    route: "/account",
    pages: [
      {
        sectionTitle: "个人管理",
        route: "/account",
        keenthemesIcon: "user",
        bootstrapIcon: "bi-person",
        sub: [
          {
            heading: "个人资料",
            route: "/account/profile/overview",
            keenthemesIcon: "profile-circle",
            bootstrapIcon: "bi-person-badge",
          },
          {
            heading: "账户设置",
            route: "/account/settings",
            keenthemesIcon: "setting-2",
            bootstrapIcon: "bi-gear",
          },
        ],
      },
    ],
  },
];

export default MainMenuConfig;