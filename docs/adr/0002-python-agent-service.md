# 0002. Agent 是独立的 Python 服务，用 LangGraph 编排

- 状态：已接受
- 日期：2026-10-27

## 背景

要用 Agent 取代原来散落在前端的 AI 调用，并且要有 RAG、记忆和成熟的评测。团队的要求是工程成熟度优先于功能丰富度。Java 生态的 Spring AI 能用，但评测（Ragas、pytest）、链路追踪（Langfuse）和 Agent 编排的主流工具都在 Python 生态。

## 决策

- Agent 作为独立的 Python 服务（FastAPI + LangGraph），放在仓库的 `agent/` 目录。
- Agent 不直接读写业务数据库，只通过 Java 的内部 API 调用业务功能（见 ADR 0003）。
- LangGraph 只用在编排层（`app/graph/`）：工具和业务逻辑不依赖 LangGraph 的类型，以后换框架只需要改这一层。
- 模型用 DeepSeek，模型 ID 和接口地址都走配置；Key 只放在 Agent 服务的环境变量里。

## 考虑过的其他方案

- Spring AI 嵌在 Java 后端里：评测和可观测的工具链要自己补，而且 Agent 出故障时会拖累交易等核心功能。
- 直接调模型 API，不用编排框架：中断等待确认、持久化、重试这些都要自己实现。

## 后果

- 两种语言、两个服务：用 Docker Compose 统一编排，用户身份只由 Java 签发的 JWT 传递。
- 评测框架先行：P0 已在 `agent/evals/` 落地，并在 CI 中自检。
