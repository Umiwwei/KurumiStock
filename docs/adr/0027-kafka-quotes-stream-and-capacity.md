# ADR 0027：行情独立消费组推送 SSE，Kafka 进入单机默认部署

- 状态：待维护者确认（新增 SSE 契约、DeepSeek 提出 Kafka 网络安全问题）
- 日期：2026-11-13
- 延续：[0010](0010-incremental-bars-in-tick-write.md)、[0021](0021-kafka-and-rocketmq.md)、[0023](0023-mq-closed-loop.md)、[0026](0026-default-outbox-in-process-consumers.md)

## 要补的证据

原行情流只有一个写库消费组，前端每分钟轮询，无法证明第二方消费或单写入者容量。
维护者选择 **Kafka 进入默认部署**，目标机器 4 核 / 8 GB；本次增加的常驻服务必须有内存上限。

## 决策

1. 保留 `kurumi-market-writer` 的单写入线程和事务后手动提交 offset。它是逐笔、K 线及交易取价的落库路径。
2. 新增 `kurumi-market-quotes` 独立消费组，收到行情只更新本实例 SSE 连接的有界缓冲，然后提交自己的 offset。
   两组互不提交对方位点；慢浏览器不在消费线程写 socket。报价组首次启动从 latest 开始，浏览器重连先取库中快照，
   不把最新报价通道当成逐笔的可靠回放通道。
3. `GET /api/market/quotes/stream?symbols=...` 要求正常用户 JWT；连接最长 30 分钟且不超过 JWT 剩余寿命。
   每用户 5 条、全实例 1000 条、每条最多 50 个股票代码，超出明确 400/429。行情是公开市场数据，不按自选归属隐藏，
   不接受 userId 或授权令牌查询参数。`seq` 用十进制字符串保留完整 int64 精度。
4. 每连接按 `(ts,seq)` 合并最新值，每 250ms 最多发送一帧；每 20 秒注释心跳。每个慢连接最多占一个虚拟写线程，
   待发值受订阅数量约束。报价组可领先写库组，界面价格不能作为成交价，成交仍经 Java 从已落库报价读取。
5. 不开 Kafka 或关闭消费者/报价组时，服务端每秒合并订阅代码批量查询 `latest_quote`，通过同一 SSE 接口推送。
   数据库查询单飞异步执行，完成或失败后冷却一秒，不占住心跳与到期检查；`consumer-enabled=false` 同时关闭两个消费组。
   两个前端页面移除自动行情轮询；断线指数退避重连并恢复当前快照，保留手动刷新。
   SSE 不补齐断线期间所有逐笔；交易页分时图追加的是报价样本，初始历史仍从原读接口获取。
6. 默认 compose 加单节点 Kafka 4.2.2，**512 MiB 硬限额**，JVM 堆 128–256 MiB、直接内存 64 MiB、元空间 96 MiB。
   一次性建主题任务另限 256 MiB，完成退出；常驻新增上限 512 MiB，初始化期间新增上限合计 768 MiB。
   broker 只接入 backend/kafka-init 的专用内部网络，不映射宿主机端口；controller 只绑定容器回环。
   数据监听器无认证，仅适用于单机受信网络；外部生产者/跨主机必须另配 SASL/ACL，被攻陷的 backend 仍可伪造行情。
   应用等待主 topic 和 DLQ 创建完成。
   显式设置日志目录到持久化卷和稳定集群 ID，容器重建后保留数据与位点。
   故障时使用 `compose.no-kafka.yml` 移除 backend 的 Kafka 初始化依赖，只等待 PostgreSQL；单改环境开关不解除 compose 依赖。
7. 保留窗口取时间和空间中先达到的限制：24 小时、每分区 1 GiB（主 topic 3 分区），32 MiB 段。
   这不是无限历史库；消费落后超过保留窗口仍会丢失可回放范围。单节点只有一份副本，磁盘损坏不保证恢复。
8. 普通部署仍没有默认实时行情供应商。`compose.market-replay.yml` 是明确的持续行情配置：文件循环、时间平移到现在、
   经 Kafka 写入，`TRADING_QUOTE_MAX_AGE=5s` 开启。它是回放实验，不代表真实实时行情。
   5 秒需大于实验中推荐负载的入库延迟和正常更新间隔；稀疏股票若 5 秒无新成交会拒绝交易，需要按源的更新约定调整。
   普通无持续源配置维持 `0s`，不会假称旧报价已经受保护。新鲜度仍按入库时间判断，只能识别停止写入，
   不能识别 Kafka 积压中刚落库的旧事件；消费延迟仍需独立门禁，本次不改已有成交取价语义。

## 为什么 Kafka 和 RocketMQ 都上

现在默认部署**只需要 Kafka**：业务事件已由 ADR 0026 的 Outbox + 进程内消费者处理，RocketMQ 是显式切换路径。

- Kafka 真正用到的是同一保留日志的两个独立消费组及独立 offset；写库组可以落后/暂停而不阻止报价组，反之亦然。
  新消费组/显式重置 offset 能读取仍保留的行情。没有用到 Kafka 事务或跨表恰好一次语义。
- RocketMQ 路径真正用到的是 tags 订阅、两个独立消费组和失败重投；业务事务与消息之间的原子性来自 PostgreSQL Outbox，
  幂等来自 `consumed_event`，**没有使用 RocketMQ 事务消息**。当前业务副作用同在一个 Java 服务内，不值得为默认部署增加第二套 broker。
- 两种产品的名字不是选型证据。如果以后不再需要独立回放/多方消费，Kafka 可关闭，SSE 由数据库路径维持可用。
  若要多实例 SSE 广播，必须重新设计报价组身份或分发层；同一个 group 的多实例只各拿部分分区，不会给每台实例广播全量。

## 验证及限制

`KafkaTickFlowIT.quoteAndWriterGroupsCommitOffsetsIndependently` 双向暂停消费组，核对真正提交到 broker 的位点，
并确认报价组将解码报价交给 SSE 缓冲。`QuoteStreamIT` 在真 HTTP 上验证无 broker 退路、重连快照、JWT 与 int64 序号。
`QuoteStreamServiceTest` 验证慢 socket 隔离、合并、限额和令牌到期；`load/test_quote_stream.mjs` 验证断线、超时、分块和令牌更新。
容量实验方法、实际环境、原始结果和拐点见 [performance.md](../performance.md)。内存限额不等于整栈 8 GB 已验收，
本机 Docker 虚拟机只有约 6 GB，Java 与发包器运行在宿主机；没有做完整模型栈的 8 GB 联合压力验收。

参考：[Kafka 消费组配置](https://kafka.apache.org/42/configuration/consumer-configs/)、
[主题保留配置](https://kafka.apache.org/42/configuration/topic-configs/)、
[官方镜像示例](https://github.com/apache/kafka/blob/4.2.2/docker/examples/README.md)。
