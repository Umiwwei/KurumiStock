# 案例：并发下资金不会被花两次，而且对得上账

这一页按「别人会怎么追问」来组织：每一层是一个问题，后面是回答和证据在哪。
证据分四种：**测试**（仓库里的自动化测试）、**数据**（做过的实验，有数字）、**指标**（运行时能看到）、**无**（只有说法）。
标「无」的地方就是这个案例现在答不上来的地方，不要在讲的时候绕过去。

设计决策见 [ADR 0025](../adr/0025-funds-freeze-ledger-quote-freshness.md)，表结构见 [database.md](../database.md#资金冻结与流水)。
测试都在 `src/test/java/com/xinwei/kurumistock/service/`。

## 主线

一个用户的钱，在任意并发的下单、撮合、撤单之下：

1. 可用余额和冻结金额都不会变成负数；
2. 挂着的买单冻结的钱加起来，不超过他有的钱；
3. 每一次余额变动都有一行流水，余额等于流水的合计。

## 1. 动机：不做会怎样

| 追问 | 回答 | 证据 |
|---|---|---|
| 以前不是已经不会扣成负数了吗？ | 是，结算一直是带条件的单条 UPDATE。缺的是另外两件事：1000 元能挂十张各 1000 元的买单，哪张成交看运气；余额被原地改，为什么是这个数查不出来 | [ADR 0009](../adr/0009-server-side-pricing-from-latest-quote.md)「后果」里原来写着「下单时也不冻结资金」 |
| 这个问题实际发生过吗？ | 没有。项目没有上线，没有真实用户，这是照着追问补的，不是照着事故补的 | 无 |

## 2. 机制：具体靠什么保证

| 追问 | 回答 | 证据 |
|---|---|---|
| 冻结怎么做的？ | 下限价买单时一条 UPDATE：`account_balance -= x, frozen_balance += x WHERE account_balance - x >= 0`。影响 0 行就是钱不够，抛异常回滚刚插入的挂单 | 测试 `FundsIntegrityIT.limitBuyFreezesLimitPriceTimesQuantity`、`secondBuyOrderCannotUseMoneyAlreadyFrozen` |
| 两个请求同时下单呢？ | 两条 UPDATE 抢同一行的行锁，后一条等前一条提交后重新求值 `WHERE`，看到的是扣过的余额。不需要 `SELECT FOR UPDATE`，也不需要提高隔离级别 | 测试 `concurrentBuyOrdersCannotFreezeTheSameMoney`：8 个线程各下一张 600 元的单，账户 1000 元，恰好 1 张成功 |
| 成交价低于限价，多冻结的钱呢？ | 成交时先全额解冻，再按成交价扣款，两步在同一个事务里。成交价不高于限价，所以解冻的钱一定够扣 | 测试 `fillBelowLimitReturnsTheDifference`：冻结 1000、成交 980、可用余额回到 9020 |
| 市价单会不会花掉冻结的钱？ | 不会，市价单只看可用余额 | 测试 `marketBuyCannotUseFrozenMoneyEither` |
| 撤单会不会解冻两次？ | 解冻只在 `UPDATE pending_orders SET status='cancelled' WHERE status='pending'` 影响了 1 行之后做，这条 UPDATE 只有一个赢家。撤单和撮合抢同一张单时也一样，输的一方什么都不做 | 测试 `cancelAndDeleteReleaseFrozenMoneyOnce`；撮合与撤单的抢占见 `PendingOrderExecutionIT.cancelledOrderDoesNotFill`、`concurrentRunnersFillEachOrderOnce` |
| 流水怎么保证不漏？ | 余额只有一个写入口 `FundsService`，UPDATE 和 INSERT 流水在同一个方法、同一个事务里，方法要求调用方已经开了事务（`MANDATORY`）。原来能直接覆盖余额的 mapper 方法删掉了 | 测试 `everyBalanceChangeHasALedgerEntry`：市价买卖、限价买卖、撤单混在一起之后，余额等于流水合计，流水里的买卖金额等于成交记录的合计，每行的 `balance_after` 等于到这一行为止的累加 |
| 客户端能不能自己填冻结金额？ | 字段在请求体的模型上，但服务端会覆盖 | 测试 `limitBuyFreezesLimitPriceTimesQuantity`（请求体带了 1.00，存进去的是 1000.00） |

## 3. 故障：每个崩溃窗口里发生什么

| 追问 | 回答 | 证据 |
|---|---|---|
| 冻结了但挂单没写成功？ | 不会出现。插入挂单、冻结、记流水在同一个数据库事务里，进程在任何一步崩溃都是整体回滚 | 测试 `concurrentBuyOrdersCannotFreezeTheSameMoney`（被拒绝的 7 张不留挂单）；事务边界见 `PendingOrderService.createPendingOrder` |
| 成交时解冻了、扣款前崩溃？ | 同上，抢占挂单、解冻、扣款、加持仓、改订单和成交记录、写 Outbox 事件都在同一个（嵌套）事务里 | 代码：`PendingOrderService.tryFill`。没有专门注入故障的测试 |
| 有人绕过 `FundsService` 直接改了余额？ | 代码拦不住，靠对账发现 | 测试 `reconcileReportsBalanceChangedWithoutLedgerEntry` |
| 管理员删了账户，挂单还冻结着钱？ | 删除时记一行把流水合计冲到 0；之后这张挂单撤销时发现没有账户，只记日志，不报错 | 测试 `adminEditsAndDeletesGoThroughTheLedger`；撤销分支没有测试 |
| 数据库主从切换、丢了已提交的事务？ | 没有考虑。部署是单个 PostgreSQL，没有副本 | 无 |

## 4. 规模：量到多少，在哪里先坏

| 追问 | 回答 | 证据 |
|---|---|---|
| 下单多了一条 UPDATE 和一条 INSERT，慢了多少？ | 没有测 | 无 |
| 同一个用户高频下单会怎样？ | 所有改余额的操作在这个用户的 `user_assets` 行上排队，是按用户串行的。不同用户之间互不影响 | 无（机制上如此，没有压测数字） |
| 流水表会长到多大？ | 一笔市价单 1 行，一笔限价买单从下单到成交 3 行。不清理、不分区 | 无 |
| 对账那条 SQL 全表汇总，数据多了呢？ | 每 5 分钟对 `account_ledger` 按用户做一次全表聚合。数据量大了要改成增量（只对上次之后有新流水的用户），现在没有做 | 无 |

这一层整层没有数字。已有的基线（[performance.md](../performance.md)）是在加冻结之前测的，没有重跑。

## 5. 取舍：否掉了什么

写在 [ADR 0025](../adr/0025-funds-freeze-ledger-quote-freshness.md)「考虑过的其他方案」里，最常被问到的两个：

- **为什么不让流水做事实源、余额从流水算？** 那样余额不可能和流水不一致。没有这样做是因为读余额的地方太多（交易页、估值、Agent 内部接口、评测的期望值 SQL）。现在是余额列为准、流水同事务记录、对账发现不一致。代价：对不上时系统知道，但不知道哪边对。
- **为什么不用触发器记流水？** 触发器绕不过去，但拿不到业务上下文（哪张挂单、什么类型）。

## 6. 运行：线上坏了怎么知道

| 追问 | 回答 | 证据 |
|---|---|---|
| 账不平了多久能发现？ | 最多 5 分钟。`FundsReconciler` 定时对账，对不上的账户数在指标 `kurumi.funds.reconcile.mismatches`，同时记 ERROR 日志（列出前 20 个账户） | 测试 `reconcileReportsBalanceChangedWithoutLedgerEntry`（定时任务的方法被直接调用） |
| 有告警吗？ | 没有。指标导出了，但部署里没有 Collector，也没有告警规则 | 无 |
| 发现之后怎么修？ | 人工。流水每行带变动后的余额，可以找到从哪一行开始余额和累加值分叉 | 无（没有写操作手册） |

## 7. 边界：它不保证什么

- **卖单不冻结持仓。** 两张卖单可以挂在同一批持仓上。不会超卖（结算时的条件 UPDATE 还在），但后一张会一直 pending。测试 `sellOrdersFreezeNothing` 把这个现状固定下来。
- **报价新鲜度默认关闭。** 机制有，测试有（`QuoteFreshnessIT`），但 `app.trading.quote-max-age` 默认是 `0s`：部署里没有持续的行情源，打开就全部无法成交。所以「行情停了还会按旧价格成交吗」现在的回答是**会**。
- **V14 之前的买单没有冻结。** 它们在成交时才扣可用余额（测试 `ordersPlacedBeforeFreezingStillSettleFromAvailableBalance`）。
- **没有 A 股的交易规则**：T+1、涨跌停、最小交易单位、交易时段、手续费都没有。这是模拟盘，不是撮合引擎；成交也不看对手盘，价格到了就全部成交。
- **流水不是防篡改的审计日志。** 有库权限的人可以改流水；对账只能发现「余额和流水不一致」，发现不了两边一起改。
- **多币种、出入金、利息**都不存在，余额只有开户、买卖、管理员调整四种来源。
