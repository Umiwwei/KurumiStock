# tools/marketdata/convert.py 调研总结

## 1. 支持的输入/输出格式与 CLI 参数

**支持的输入格式与命令：**
- `binance-trades`：Binance 现货 trades（zip 或解压后的 csv）
- `binance-aggtrades`：Binance 现货 aggTrades（zip 或 csv）
- `databento-trades`：Databento trades CSV 编码（需有 symbol 列）

**输出格式：**
- 规范化逐笔文件（`ticks.csv` 或 `ticks.csv.gz`），字段为：
  `ts,symbol,seq,price,size,side`
  - `ts`: ISO8601 UTC 时间（纳秒精度）
  - `symbol`: 交易对代码
  - `seq`: 交易所原始序列号（Databento 为 publisher_id<<32|sequence）
  - `price/size`: 以小数形式存储，最多 8 位小数
  - `side`: B/S/N（买方/卖方主动，或未定义）

**CLI 参数：**
- `binance/databento` 命令：
  - `inputs`: 多个输入文件路径（支持 zip）
  - `-o/--output`: 输出文件路径
  - `binance-trades` 特有 `--symbol`：单文件时指定 symbol（默认从文件名推断）
  - `databento-trades` 特有 `--ts {recv,event}`：选择时间字段（默认 `recv`）

**统计命令 `describe`：**
- `input`: 规范化 ticks 文件
- `--top`: 输出最活跃的 top 个 symbol（默认 10）

---

## 2. 错误处理策略

**核心异常类：**
- `ConvertError`: 自定义异常，用于统一错误信息（行号 + 原因），被 `main()` 捕获并返回 exit code 1

**关键异常场景与处理逻辑：**

| 场景 | 错误信息示例 | 行号/函数 |
|------|-------------|----------|
| zip 中不是恰好一个 csv | `xxx.zip: zip 里应该正好有一个 csv，实际 [...]` | `open_text()` |
| Binance 文件列数不足 | `xxx.csv:L: 应有 N 列，实际 M 列` | `read_binance()` |
| 非法数字（qty/price） | `xxx.csv:L: qty 不是数字：'xxx'` | `read_binance()` / `decimal_text()` |
| 非法时间/格式 | `xxx.csv:L: 时间或编号不是整数：[...]` | `binance_time_ns()` / `databento_ts()` |
| Binance `is_buyer_maker` 非 true/false | `xxx.csv:L: is_buyer_maker 应为 true/false：...` | `read_binance()` |
| Databento 侧边字段非法 | `side 应为 A/B/N：'x'` | `read_databento()` / `databento_price()` |
| 价格/数量为 0 或负 | `xxx.csv:L: qty 不是数字：...` / 无声跳过（`skipped.count++`） | `read_binance()` / `read_databento()` |
| 文件未按时间排序 | `xxx: 第 L 条记录的时间 ... 早于上一条...` | `checked_order()` |
| describe 输入为空 | `文件里没有成交` | `describe()` |
| describe 表头不匹配 | `xxx: 表头应为 ts,symbol,seq,price,size,side，实际 [...]` | `read_normalized()` |
| 参数非法（如多个 binance 文件指定 `--symbol`） | `--symbol 只能用于单个输入文件` | `main()` |

**安全处理策略：**
- 转换中途失败时，使用临时文件 + `os.replace()` 保证输出原子性，不留半截文件
- 跳过无效记录（数量/价格为 0 或负）时，不中断流程，只计数 `skipped` 并在最终输出中提示

---

## 3. 关键函数与行号

- `binance_trades`, `binance_aggtrades`, `databento_trades`, `describe` 子命令 → `main()` (L287–316)
- `read_binance()` (L133–172)：处理 trades/aggTrades，提取时间/价格/数量/方向
- `read_databento()` (L180–213)：处理 Databento trades，组合 publisher_id+sequence 为 seq
- `checked_order()` (L92–102)：时间非递减校验
- `decimal_text()` (L63–73)：价格/数量校验与归一化（8 位小数）
- `databento_price()` (L158–169)：处理 Databento 定点/小数价格与未定义值
- `format_ts()`/`parse_iso_ns()` (L42–52)：ISO 时间 ↔ 纳秒
- `open_text()`/`open_output()` (L76–90)：统一读取 txt/gz/zip
- `convert()` (L244–264)：合并多文件并写入
- `describe()` (L217–243)：统计笔数、symbol 数、每秒笔数分位数、最活跃 symbol
