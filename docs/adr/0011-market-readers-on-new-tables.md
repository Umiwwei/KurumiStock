# 0011. 行情读取方切到新表，删掉旧表回退和行情写接口

- 状态：已接受
- 日期：2026-10-31

## 背景

[ADR 0008](0008-market-data-replay-and-tick-store.md) 新建了 `market_tick`、`latest_quote`，[ADR 0010](0010-incremental-bars-in-tick-write.md) 又从逐笔聚合出 `market_bar_1m`、`market_bar_1d`。但行情页的旧接口（`/stock_data/*`、`/wxstock/*`）和 Agent 内部接口还在读旧表 `stock_data_realtime`、`stock_data_history`，dev 的演示行情也只写在旧表里，所以 [ADR 0009](0009-server-side-pricing-from-latest-quote.md) 在 dev 打开了 `app.trading.legacy-quote-fallback`，市价单和撮合会回退到旧表。

约束：

- 前端正在另一个会话里重写，这一步不改前端，旧接口的路径和返回结构要保持不变。
- P1 Agent 服务按 `docs/api/agent-internal-v1.yaml` 调内部接口，契约要向后兼容。
- 新表的时间是 `TIMESTAMPTZ`（UTC），旧接口返回的是不带时区的本地时间字符串。

## 决策

- 所有读取方改读新表，经同一个 jOOQ 组件 `MarketDataReader`：
  - 最新价：`latest_quote`；
  - 分时（`/stock_data/real/*`）：`market_bar_1m` 的收盘价；
  - 日线（`/stock_data/{code}`、高级搜索、Agent 的 `/stocks/{code}/bars`）、前收盘：`market_bar_1d`。
- 对外的时间按 `app.marketdata.zone`（默认 `Asia/Shanghai`）换算成本地时间，格式和以前一样。日线的时间是收盘那笔成交的时间。
- 新表里没有的字段：换手率（要流通股本）、分时的买卖量，旧接口固定返回 0，Agent 的 `turnoverRate` 返回 null（契约里本来就是可空）。涨跌额、涨跌幅、振幅改为相对前一根日线的收盘价计算，不再存。
- 删掉 `app.trading.legacy-quote-fallback`：演示行情由 `db/gen_demo_data.py` 直接写进 `market_bar_1d`、`market_bar_1m`、`latest_quote`，dev 和生产的价格来源一样。
- 删掉 `POST /wxstock`、`DELETE /wxstock/{code}` 和调试用的 `GET /stock_data`（返回全部历史）。行情只由 marketdata 组件写入，没有 HTTP 写接口。
- 旧表 `stock_data_realtime`、`stock_data_history` 这一步不删，代码里已经没有读写方；删表放到单独的迁移里，确认没有遗留数据要迁移后再做。

## 考虑过的其他方案

- **给行情页新开一套 REST 接口（`/api/market/...`），旧接口原样留着**：前端重写时可以直接用新接口，但旧接口不改就还得读旧表，回退开关也删不掉。等前端重写确定需要什么，再加新接口。
- **旧接口返回新的字段（带时区的时间、成交额等）**：前端要跟着改，而前端正在重写，不在这一步的范围里。
- **分时读 `market_tick`**：逐笔只保留 7 天、量大；分时图用 1 分钟线足够。
- **时间直接按服务器时区换算**：部署在 UTC 的机器上，A 股的时间会差 8 小时；用显式配置更可控。

## 后果

- `/stock_data/{code}` 和 `POST /stock_data/{code}` 最多返回最近 2000 根日线（约 8 年），以前返回全部；超过时静默截断，没有分页参数。前端重写时设计带分页的新接口。
- 旧接口的返回结构不变，但数据变了：换手率、买卖量为 0；`GET /wxstock/all` 返回所有股票的最新价（以前只返回一行）；高级搜索真正分页并返回总数（以前一次返回全部、总数为 0），时间条件不再依赖是否选了交易所。
- `docs/api/openapi.yaml` 少了三个操作；Agent 内部契约不变。
- dev 下已有的旧表数据不再被读取，也不会被清理，直到删表的迁移。
- 后续：
  - 迁移删掉 `stock_data_realtime`、`stock_data_history`，以及只为它们存在的 `RealStock`、`StockDataHistory`、`WxStock` 等模型（模型现在作为旧接口的响应结构保留）。
  - 前端重写时设计新的行情接口（K 线、分时、报价），并用 SSE 推送。
