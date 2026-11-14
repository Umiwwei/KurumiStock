"""一轮对话：装配提示词、会话记忆和状态图，产出给前端的事件流。

事件（SSE 的 event 名 → data 的 JSON）：

| event | data | 说明 |
|---|---|---|
| meta | conversationId, prompt | 第一条事件。prompt 是「名称@版本」 |
| delta | text | 回答的一段文字，按顺序拼起来就是完整回答 |
| tool_call | name, args | 开始调用一个工具 |
| tool_result | name, ok, error | 工具调用结束；error 是错误码 |
| done | answer, stop, usage, toolCalls, citations? | 最后一条事件。stop: answered / output_limit / filtered |
| error | code | 出错时代替 done 作为最后一条事件。给用户看的文案由前端按 code 映射 |

done 的 ``citations`` 是可选字段（D5，p2-rag-plan §4.3）：RAG 开启且有检索命中、回答里的引用编号又都能在
本次检索结果里找到时才出现，内容为 ``[{"id", "title", "score"}]``——本轮全部命中、按检索顺序，第 n 个
元素对应正文里的编号 [n]（前端按数组下标编号即可与正文一致）。没有命中、回答没写编号、模型编了越界编号
（降级并记日志）或 RAG 关闭时都没有这个字段——旧客户端忽略未知字段，行为与 P1 一致。

error 的 code：model_error（模型调用失败，已重试一次）、agent_unavailable（熔断中）、
budget_daily_exhausted / budget_monthly_exhausted（全站额度用尽，见 app/budget.py）、
task_budget_exhausted / task_timeout（配置了任务级 token/墙钟预算且用尽，M2 任务接口用）、internal。
M2 后台任务被取消时还会以 error(cancelled) 结束；/v1/chat 不配置取消检查，不会出现这个码。

模型因 finish_reason=length 被截断、且任务输出预算还有剩余时，会在状态图里自动续写同一回答
（见 app/graph/turn.py）；对前端仍然只有一个 done/error 终结事件，delta 依次拼接就是完整回答。

执行核心在 app/runner.py 的 TurnRunner（M2 起 /v1/chat 与后台任务共用）。ChatService 只做依赖装配和
同步接口，/v1/chat 的可观察行为（事件类型/顺序/字段、错误码、限额、追踪、计费）与抽出前一致。
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from .auth import CurrentUser
from .citations import CitationHit
from .graph.turn import TurnLimits
from .memory import ConversationStore
from .memory_service import MemoryService
from .metrics import AgentMetrics, noop_metrics
from .model import ChatModel
from .prompts import Prompt
from .quota import DailyTokenBudget
from .runner import TurnRunner
from .tools.registry import ToolExecutor
from .tracing import Tracer


@dataclass
class ChatService:
    model: ChatModel
    tools: ToolExecutor
    memory: ConversationStore
    prompt: Prompt
    tracer: Tracer
    limits: TurnLimits = TurnLimits()
    budget: DailyTokenBudget | None = None
    # RAG 检索（D5）：RAG_ENABLED=true 时由 app/main.py 注入 build_retriever 的结果；None = 关闭。
    # 字段与 TurnRunner 一一对应，/v1/chat 与 M2 后台任务共用同一套行为。
    retriever: Callable[[str], list[CitationHit]] | None = None
    # 长期记忆（P3）：MEMORY_ENABLED=true 时由 app/main.py 注入；None = 关闭，不调记忆接口、提示词不变
    memories: MemoryService | None = None
    # 写工具由共享任务入口和 TurnRunner 的来源策略门控，默认关闭。
    write_tools: bool = False
    # AGENT_REPORT_PROVIDER_USAGE=true（只给评测）时 done.usage 带上按供应商分开的用量
    report_provider_usage: bool = False
    metrics: AgentMetrics = field(default_factory=noop_metrics)
    # LangGraph checkpoint saver（ADR 0029）：只给带任务授权的后台任务用；None = 不做 checkpoint
    checkpointer: Any = None

    def __post_init__(self) -> None:
        self._runner = TurnRunner(model=self.model, tools=self.tools, memory=self.memory,
                                  prompt=self.prompt, tracer=self.tracer, limits=self.limits,
                                  budget=self.budget, retriever=self.retriever, memories=self.memories,
                                  write_tools=self.write_tools, report_provider_usage=self.report_provider_usage,
                                  metrics=self.metrics, checkpointer=self.checkpointer)

    @property
    def runner(self) -> TurnRunner:
        """共享的 TurnRunner，供 M2 后台任务注册表复用（同一套状态图、会话记忆、预算和追踪）。"""
        return self._runner

    def _bound_runner(self) -> TurnRunner:
        """按当前字段生成一个轻量副本：共享编译好的状态图（_graph/_specs），不重建、不改写共享实例。"""
        runner = copy.copy(self._runner)
        runner.model, runner.tools, runner.memory = self.model, self.tools, self.memory
        runner.prompt, runner.tracer = self.prompt, self.tracer
        runner.limits, runner.budget = self.limits, self.budget
        runner.retriever = self.retriever
        runner.memories = self.memories
        runner.write_tools = self.write_tools
        runner.report_provider_usage = self.report_provider_usage
        runner.metrics = self.metrics
        return runner

    async def turn(self, user: CurrentUser, text: str, conversation_id: str | None) -> AsyncIterator[dict[str, Any]]:
        # 执行核心在 TurnRunner。依赖字段在构造后仍可替换（测试换 tracer/tools/budget，main.py 按关键字
        # 构造），所以每次执行都用一个绑定当前依赖的浅副本：_graph/_specs 共享，其余字段指向当前对象。
        # 不要改写共享的 self._runner——否则并发请求会互相看到对方的 tracer/budget。
        stream = self._bound_runner().run(user, text, conversation_id, allow_writes=True)
        try:
            async for event in stream:
                yield event
        finally:
            # 客户端中途断开（GeneratorExit）时必须立即关闭内层生成器，让 runner 的 finally（span.end、
            # budget.charge）在本次 aclose 里执行完；否则要等事件循环回收异步生成器，断线收尾会延后。
            await stream.aclose()
