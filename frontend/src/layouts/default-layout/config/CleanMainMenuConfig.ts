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
          }
        ],
      },
      {
        sectionTitle: "新闻子模块",
        route: "/news",
        keenthemesIcon: "element-7",
        bootstrapIcon: "bi-layers",
        sub:[
          {
            heading: "新闻列表",
            route: "/news/newsTable"
          },
          {
            heading: "RSS订阅管理",
            route:"/news/rssTable"
          }
        ],
      },
    ]
  }
];

export default MainMenuConfig;
