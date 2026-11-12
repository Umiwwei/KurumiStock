// 检查已提交的 src/api/generated/openapi.d.ts 是否和 docs/api/openapi.yaml 一致，
// 不一致就失败：npm run check-api-types。只读，不会改动仓库里的文件。
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import { GEN_COMMAND, OUTPUT_URL, generate } from "./api-types.mjs";

const committedPath = fileURLToPath(OUTPUT_URL);
let committed;
try {
  committed = readFileSync(committedPath, "utf8");
} catch {
  console.error(`✗ 找不到 ${committedPath}，请运行 ${GEN_COMMAND} 生成并提交。`);
  process.exit(1);
}

let expected;
try {
  expected = await generate();
} catch (e) {
  console.error(`✗ 读取或解析 docs/api/openapi.yaml 失败：${e.message ?? e}`);
  process.exit(1);
}
if (committed === expected) {
  console.log("✓ src/api/generated/openapi.d.ts 与 docs/api/openapi.yaml 一致");
} else {
  // 把应有的内容写到临时目录，方便 diff 排查
  const dir = mkdtempSync(join(tmpdir(), "api-types-"));
  const expectedPath = join(dir, "openapi.d.ts");
  writeFileSync(expectedPath, expected);
  console.error(
    "✗ src/api/generated/openapi.d.ts 已过期（和 docs/api/openapi.yaml 对不上）。\n" +
      `  请在 frontend/ 下运行 ${GEN_COMMAND}，把更新后的文件一起提交。\n` +
      `  应有的内容在 ${expectedPath}，可以 diff 对比。`
  );
  process.exit(1);
}
