// 重新生成 src/api/generated/openapi.d.ts：npm run gen:api
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { OUTPUT_URL, generate } from "./api-types.mjs";

const out = fileURLToPath(OUTPUT_URL);
mkdirSync(dirname(out), { recursive: true });
writeFileSync(out, await generate());
console.log(`✓ 已生成 ${out}`);
