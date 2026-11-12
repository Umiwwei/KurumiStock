# 0009. 成交价由服务端从 latest_quote 取，演示行情只在 dev 回退到旧表

- 状态：已接受；dev 回退到旧表的部分已被 [ADR 0011](0011-market-readers-on-new-tables.md) 取代
- 日期：2026-10-30

## 背景

市价单的成交价原来直接用请求体里的 `currentPrice`：登录用户可以用 0.01 的价格买入任何股票，成交记录、持仓成本、余额都按这个价格算。限价单同样把客户端的当前价写进订单。

挂单撮合取价时，没有行情就返回 `0.0`，买入限价单会被当成「最新价 0 ≤ 限价」直接成交；成交时扣款按限价、持仓成本按最新价，两个价格不一致。取一个价要查出 23 小时的数据。撮合方法标了 `@Scheduled`，但应用没有 `@EnableScheduling`，所以这些问题一直没有暴露。

[ADR 0008](0008-market-data-replay-and-tick-store.md) 新增了 `latest_quote`（每只股票一行最新成交），并约定市价单和撮合以后读这张表。但 dev 的演示行情由 `db/gen_demo_data.py` 生成，只写在旧表 `stock_data_realtime` 里，A 股代码（`600519` 等）在 `latest_quote` 里没有；回放默认关闭，回放的又是另一批代码（美股）。

## 决策

- 市价单和挂单撮合都只用服务端的价格（`QuoteService`）。请求体不再有 `currentPrice`，客户端多传的字段被忽略。
- 价格来源是 `latest_quote`。配置 `app.trading.legacy-quote-fallback=true` 时，`latest_quote` 里**没有这只股票**才取 `stock_data_realtime` 里最新的一行。这个开关只在 dev 打开（演示数据还要能交易）；生产和测试关闭。
  - 两边的代码不重叠（演示行情是 A 股代码，回放是美股代码），所以按股票回退不会把新旧两种价格混用在同一只股票上。
  - 因为 dev 下旧表是价格来源，写旧表的 `POST /wxstock`、`DELETE /wxstock/{code}` 改为只给管理员。
- 没有价格（或价格不是正数）时：市价单返回 409，不写任何数据；挂单保持 pending，下一轮再试。
- 成交价按业务表的精度（`NUMERIC(12,3)`）取整，成交记录、持仓成本、余额变动都用这同一个价格；成交金额保留 2 位小数。限价单按最新价成交（买入：最新价 ≤ 限价；卖出：最新价 ≥ 限价）。
- 结算用带条件的单条 UPDATE：余额不足、持仓不足、没有资产账户时市价单返回 422，挂单保持 pending；不会把余额扣成负数，也不会卖出没有的持仓。连续买入时持仓成本按数量加权平均。
- 每张挂单在单独的事务里撮合，先 `UPDATE pending_orders SET status = 'executed' WHERE … AND status = 'pending'`，影响 0 行就放弃，所以一张挂单最多成交一次。用户只能把仍在挂单中的订单改成 `cancelled`，不能改回 `pending` 或直接改成 `executed`。
- 上面这些修好之后才打开 `@EnableScheduling`（`SchedulingConfig`）：dev、prod 默认开启，`app.scheduling.enabled=false` 关闭，test profile 关闭。

## 考虑过的其他方案

- **只读 `latest_quote`，不回退**：生产行为最干净，但 dev 里所有演示股票都无法下市价单、挂单也永远不会成交，直到有人把演示数据改写进新表。
- **把演示行情改写进 `latest_quote`**（改 `gen_demo_data.py`）：行情页、Agent 还在读旧表，两张表的价格会不一致；等这些读取方切到新表时一起做更合适。
- **按时间比较新旧两张表，取更新的那个**：同一只股票可能来回在两个来源之间跳；旧表任何人都能写（改之前），会变成价格注入的入口。
- **保留客户端价格，只校验和服务端价格的偏差**：仍然要服务端取价，校验只是多一个失败点。Agent 设计里「执行前重新取价、偏差超过 1% 作废」是给待确认操作用的，和这里不冲突。

## 后果

- 前端不再发送 `currentPrice`；页面上显示的当前价只是展示，实际成交价可能不同。
- 生产环境只有 `latest_quote` 里有的股票能交易，没有行情时下市价单会失败，这是预期行为。
- 挂单在余额或持仓不足时一直保持 pending，不会自动作废；下单时也不冻结资金。（买单的这一条已被 [ADR 0025](0025-funds-freeze-ledger-quote-freshness.md) 取代：下单时冻结资金，钱不够直接拒绝。）
- 后续：
  - 把行情页、Agent 取价、`gen_demo_data.py` 切到新表后，删掉回退开关。
  - ~~限价单成交后，`trade_orders` 和下单时写的 `PENDING` 成交记录不会更新，需要把挂单和订单、成交记录关联起来。~~ 见 [ADR 0012](0012-live-asset-valuation-and-linked-limit-orders.md)。
  - 是否需要拒绝过旧的报价（例如收盘后、回放停止后）。
