/* eslint-env node */
require("@rushstack/eslint-patch/modern-module-resolution");

module.exports = {
  root: true,
  // 自动生成的接口类型：npm run lint 带 --fix，不排除的话会把整个文件重排，check-api-types 随即失败
  ignorePatterns: ["src/api/generated/"],
  extends: [
    "plugin:vue/vue3-essential",
    "eslint:recommended",
    "@vue/eslint-config-typescript",
    "@vue/eslint-config-prettier",
  ],
  parserOptions: {
    ecmaVersion: "latest",
  },
};
