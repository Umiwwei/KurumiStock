import type { Component } from "vue";
import {
  Bell,
  ChatDotRound,
  ChatLineSquare,
  Collection,
  Connection,
  DataAnalysis,
  EditPen,
  Finished,
  MagicStick,
  Notebook,
  Odometer,
  PartlyCloudy,
  Reading,
  Star,
  Tickets,
  TrendCharts,
  UserFilled,
  Wallet,
} from "@element-plus/icons-vue";

export interface MenuEntry {
  title: string;
  icon: Component;
  route: string;
}

export interface MenuSection {
  /** 分组标题，侧栏收起时不显示 */
  heading?: string;
  /** 只给管理员看的分组 */
  admin?: boolean;
  entries: MenuEntry[];
}

// 侧栏只有一级菜单，每项直达一个页面；同一模块的子功能放在页面里用标签页切换
export const menu: MenuSection[] = [
  {
    entries: [{ title: "Dashboard", icon: Odometer, route: "/dashboard" }],
  },
  {
    heading: "交易",
    entries: [
      { title: "行情交易", icon: TrendCharts, route: "/trade" },
      { title: "持仓与订单", icon: Wallet, route: "/portfolio" },
      { title: "自选股", icon: Star, route: "/watchlist" },
      { title: "历史行情", icon: DataAnalysis, route: "/market" },
    ],
  },
  {
    heading: "智能",
    entries: [
      { title: "AI 助手", icon: MagicStick, route: "/assistant" },
      { title: "助手记忆", icon: Collection, route: "/memory" },
    ],
  },
  {
    heading: "资讯与社区",
    entries: [
      { title: "新闻资讯", icon: Reading, route: "/news" },
      { title: "社区", icon: ChatLineSquare, route: "/forum" },
      { title: "私信", icon: ChatDotRound, route: "/messages" },
    ],
  },
  {
    heading: "个人",
    entries: [
      { title: "通知中心", icon: Bell, route: "/notifications" },
      { title: "待办", icon: Finished, route: "/todos" },
      { title: "笔记", icon: Notebook, route: "/notes" },
      { title: "天气", icon: PartlyCloudy, route: "/weather" },
      { title: "意见反馈", icon: EditPen, route: "/feedback" },
    ],
  },
  {
    heading: "管理",
    admin: true,
    entries: [
      { title: "用户与权限", icon: UserFilled, route: "/admin/users" },
      { title: "反馈处理", icon: Tickets, route: "/admin/feedback" },
      { title: "资讯源", icon: Connection, route: "/admin/news-sources" },
    ],
  },
];
