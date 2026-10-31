import type { Component } from "vue";
import {
  ChatDotRound,
  Collection,
  DataLine,
  Odometer,
  Reading,
  Tickets,
  Tools,
} from "@element-plus/icons-vue";

export interface MenuLink {
  title: string;
  route: string;
}

export interface MenuEntry {
  title: string;
  icon: Component;
  /** 只有一个入口时直接链到 route；有 children 时展开成二级菜单 */
  route?: string;
  children?: MenuLink[];
}

export interface MenuSection {
  /** 分组标题，侧栏收起时不显示 */
  heading?: string;
  entries: MenuEntry[];
}

export const menu: MenuSection[] = [
  {
    entries: [{ title: "驾驶舱", icon: Odometer, route: "/dashboard" }],
  },
  {
    heading: "金融交易",
    entries: [
      {
        title: "金融服务",
        icon: DataLine,
        children: [
          { title: "数据仓库", route: "/financial/table" },
          { title: "AI客服", route: "/financial/ai-chat" },
        ],
      },
      {
        title: "交易管理",
        icon: Tickets,
        children: [
          { title: "自选管理", route: "/financial/pick-stock" },
          { title: "交易记录", route: "/financial/trade-record" },
          { title: "投诉反馈", route: "/financial/feedback" },
          { title: "投诉反馈管理", route: "/financial/feedback-manage" },
        ],
      },
    ],
  },
  {
    heading: "新闻资讯",
    entries: [
      {
        title: "RSS服务",
        icon: Reading,
        children: [
          { title: "RSS源列表", route: "/news/sources" },
          { title: "获取记录", route: "/news/fetch-logs" },
          { title: "文章列表", route: "/news/articles" },
        ],
      },
    ],
  },
  {
    heading: "工具中心",
    entries: [
      {
        title: "实用工具",
        icon: Tools,
        children: [
          { title: "天气查询", route: "/tools/weather" },
          { title: "待办事项", route: "/tools/todo" },
          { title: "用户主页", route: "/tools/users" },
          { title: "用户权限管理", route: "/tools/userrole" },
          { title: "用户管理", route: "/tools/usermanage" },
        ],
      },
    ],
  },
  {
    heading: "聊天服务",
    entries: [
      {
        title: "通讯",
        icon: ChatDotRound,
        children: [
          { title: "聊天主界面", route: "/chat/main" },
          { title: "好友申请处理", route: "/chat/friendCheck" },
        ],
      },
    ],
  },
  {
    heading: "社区论坛",
    entries: [
      {
        title: "论坛服务",
        icon: Collection,
        children: [
          { title: "论坛列表", route: "/forum/list" },
          { title: "创建帖子", route: "/forum/create" },
          { title: "我的帖子", route: "/forum/user-posts" },
        ],
      },
    ],
  },
];
