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
      }
    ],
  },
  {
    heading: "Hasaci",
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
            route: "/crafted/Financial/table"
          },
          {
            heading: "客服",
            route:"/crafted/Financial/chat"
          },
          {
            heading: "自选管理",
            route: "/crafted/Financial/PickStockManagement"
          },
          {
            heading: "投诉与反馈",
            route: "/crafted/Financial/Feedback"
          }
        ],
      },
    ]
  },
  {
    heading: "SCP",
    route: "/crafted",
    pages:[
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
        route: "/Financial",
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
