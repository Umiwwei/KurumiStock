// 从 docs/api/openapi.yaml 生成前端接口类型，gen-api-types.mjs 和 check-api-types.mjs 共用。
// 契约由后端代码生成（ADR 0006），前端类型再从契约生成：契约变了，这里的输出就会变。
import openapiTS, { astToString } from "openapi-typescript";

export const SPEC_URL = new URL("../../docs/api/openapi.yaml", import.meta.url);
export const OUTPUT_URL = new URL(
  "../src/api/generated/openapi.d.ts",
  import.meta.url
);
export const GEN_COMMAND = "npm run gen:api";

const HEADER = `/**
 * 自动生成，不要手改。
 * 来源：docs/api/openapi.yaml，生成命令：${GEN_COMMAND}（在 frontend/ 下）。
 * 契约变了之后重新生成并一起提交；npm run check-api-types 会检查这个文件是否过期。
 */
`;

export async function generate() {
  const ast = await openapiTS(SPEC_URL);
  return HEADER + "\n" + astToString(ast);
}
