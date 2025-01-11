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
            heading: "聊天",
            route:"/chat/chat"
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
        ],
      },
      {
        sectionTitle: "天气模块",
        route: "/weather",
        keenthemesIcon: "element-7",
        bootstrapIcon: "bi-layers",
        sub:[
          {
            heading: "天气",
            route:"/weather/weatherList"
          }
        ],
      },
      {
        sectionTitle: "待办事项模块",
        route: "/projectTodo",
        keenthemesIcon: "element-7",
        bootstrapIcon: "bi-layers",
        sub:[
          {
            heading: "事项列表",
            route:"/projectTodo/projectTodoList"
          }
        ],
      },
    ]
  }
];

export default MainMenuConfig;
