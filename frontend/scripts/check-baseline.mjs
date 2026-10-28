// 存量的类型错误和 lint 错误还没清完，CI 先按基线卡住：数量只能减少，不能增加。
// 修掉一些之后，把 quality-baseline.json 里的数字改小，一起提交。
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import process from "node:process";

const baseline = JSON.parse(
  readFileSync(new URL("../quality-baseline.json", import.meta.url))
);

function run(cmd, args) {
  try {
    return execFileSync(cmd, args, {
      encoding: "utf8",
      maxBuffer: 256 * 1024 * 1024,
      stdio: ["ignore", "pipe", "pipe"],
    });
  } catch (e) {
    return e.stdout ?? ""; // 有错误时命令以非零退出，输出照样要统计
  }
}

const tsOutput = run("npx", ["vue-tsc", "--noEmit"]);
const typeErrors = tsOutput
  .split("\n")
  .filter((l) => l.includes("error TS")).length;

const lintJson = run("npx", [
  "eslint",
  ".",
  "--ext",
  ".vue,.js,.jsx,.cjs,.mjs,.ts,.tsx,.cts,.mts",
  "--ignore-path",
  ".gitignore",
  "--format",
  "json",
]);
const lintResults = JSON.parse(lintJson);
const lintErrors = lintResults.reduce((n, f) => n + f.errorCount, 0);

const details = {
  typeErrors: () => tsOutput.split("\n").filter((l) => l.includes("error TS")),
  lintErrors: () =>
    lintResults.flatMap((f) =>
      f.messages
        .filter((m) => m.severity === 2)
        .map(
          (m) =>
            `${f.filePath}:${m.line}:${m.column} ${m.message} (${m.ruleId})`
        )
    ),
};

let failed = false;
for (const [name, actual] of [
  ["typeErrors", typeErrors],
  ["lintErrors", lintErrors],
]) {
  const allowed = baseline[name];
  if (actual > allowed) {
    failed = true;
    console.error(`✗ ${name}: ${actual}，超过基线 ${allowed}。当前全部错误：`);
    console.error(details[name]().join("\n"));
  } else if (actual < allowed) {
    console.log(
      `✓ ${name}: ${actual}（比基线 ${allowed} 少，可以把 quality-baseline.json 改成 ${actual}）`
    );
  } else {
    console.log(`✓ ${name}: ${actual}`);
  }
}
if (failed) {
  process.exit(1);
}
