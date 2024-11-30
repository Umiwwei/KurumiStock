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
        sectionTitle: "Financial",
        route: "/Financial",
        keenthemesIcon: "element-7",
        bootstrapIcon: "bi-layers",
        sub:[
          {
            heading: "table",
            route: "/crafted/Financial/table"
          },
          {
            heading: "chat",
            route:"/crafted/Financial/chat"
          }
        ],
      },
    ]
  }
];

export default MainMenuConfig;
