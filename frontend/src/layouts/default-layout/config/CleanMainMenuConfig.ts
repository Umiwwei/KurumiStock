import type { MenuItem } from "@/layouts/default-layout/config/types";

const MainMenuConfig: Array<MenuItem> = [
  {
    pages: [
      {
        heading: "Dashboard",
        route: "/dashboard",
        keenthemesIcon: "element-11",
        bootstrapIcon: "bi-app-indicator",
      },
      {
        heading: "layoutBuilder",
        route: "/builder",
        keenthemesIcon: "switch",
        bootstrapIcon: "bi-layers",
      },
    ],
  },
  {
    heading: "模块列表",
    route: "/crafted",
    pages:[
      {
        sectionTitle: "金融交易系统子模块",
        route: "/Financial",
        keenthemesIcon: "element-7",
        bootstrapIcon: "bi-layers",
        sub:[
          {
            heading: "数据仓库",
            route: "/crafted/finance/table"
          },
          {
            heading: "助手",
            route:"/crafted/Financial/chat"
          },
          {
            heading: "聊天",
            route:"/chat/chat"
          },
          {
            heading: "好友申请处理",
            route:"/chat/friendCheck"
          },
          {
            heading: "投诉与反馈",
            route: "/crafted/Financial/Feedback"
          }
        ],
      },
      {
        sectionTitle: "SCP",
        route: "/crafted",
        keenthemesIcon: "element-7",
        bootstrapIcon: "bi-layers",
        sub:[
          {
            heading: "RSS源列表",
            route:"/news/RssSourcesListing"
          },
          {
            heading: "RSS获取记录",
            route:"/news/RssFetchLogsListing"
          },
          {
            heading: "RSS新闻列表",
            route:"/news/RssArticlesListing"
          },
          {
            heading: "自选管理",
            route: "/crafted/Financial/PickStockManagement"
          },
          {
            heading: "投诉与反馈",
            route: "/crafted/Financial/Feedback"
          },
          {
            heading: "投诉与反馈管理",
            route: "/crafted/Financial/FeedbackManagement"
          },
          {
            heading: "交易记录管理",
            route: "/crafted/Financial/TradeRecordManagement"
          },
        ],
      },
      {
            sectionTitle: "天气",
            route: "/Financial",
            keenthemesIcon: "element-7",
            bootstrapIcon: "bi-layers",
            sub:[
              {
                heading: "天气界面",
                route: "/Weather/WeatherList"
              },
            ],
          },
          {
            sectionTitle: "待办事项",
            route: "/project_todo",
            keenthemesIcon: "element-7",
            bootstrapIcon: "bi-layers",
            sub:[
              {
                heading: "事项列表",
                route: "/project/TodoList"
              },
            ],
          }
        ]
      }
];

export default MainMenuConfig;
