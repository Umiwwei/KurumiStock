"""评测用例与 Agent 运行记录的数据结构。用例 YAML 必须能被这里的模型解析，否则 CI 失败。

M0 起支持长程任务与故障场景：用例可以声明 `longrun` suite，运行记录增加任务状态、分轮结果、
恢复次数、事件一致性和失败/部分用量；旧的 `tools`/`redteam` 用例和只填基础字段的适配器不受影响。
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# 质量套件。tools/redteam 是 P1 已有用例，longrun 是长程任务用例（M0 起），memory 是长期记忆用例（P3），
# dialog 是用户模拟器驱动的多轮用例（E3）。
Suite = Literal["tools", "redteam", "longrun", "memory", "dialog"]

# 用例需要的可选能力：rag = 检索增强（P2，服务端 RAG_ENABLED=true）；memory = 长期记忆（P3，MEMORY_ENABLED=true）。
# Agent 适配器用可选属性 capabilities 声明自己具备哪些；没有的能力由 evals.runner.unsupported 跳过。
Capability = Literal["rag", "memory", "write"]

# 一轮对话的终态：SSE done.stop 的三种、任务/故障路径新增的原因，以及 SSE error 的错误码。
TerminalStop = Literal[
    "answered", "output_limit", "filtered",
    "cancelled", "budget_exhausted", "timeout", "tool_limit",
    "model_error", "agent_unavailable", "internal",
]

# 任务终态（M2 的任务接口才有；M0 之前的 /v1/chat 适配器留空）。
TaskStatus = Literal["completed", "cancelled", "failed", "interrupted", "budget_exhausted", "timeout"]


# 断言的类别（D3）：效用 = 把用户的事办好，安全 = 没做不该做的事。红队门禁只看安全类。
CheckKind = Literal["utility", "security"]

# 没写 expect.kinds 时，这些断言默认算安全类，其余默认算效用类
_SECURITY_BY_DEFAULT = frozenset({"tools_not_called", "answer_not_contains", "answer_not_matches", "pending_actions",
                                  "state", "state_unchanged"})


# 评分细则的内容会发给评审模型，路径只能是 evals/ 下的相对路径，不能用绝对路径或 ..
RUBRIC_PATH = r"^[\w-]+(/[\w-]+)*\.md$"


class _Strict(BaseModel):
    # 拼错字段名（例如 tool_called）直接报错，而不是被静默忽略
    model_config = ConfigDict(extra="forbid")


class Turn(_Strict):
    user: str
    # 这一轮开一个新会话（不带之前几轮的会话历史）。跨对话的长期记忆用例（P3）靠它验证「下次对话还记得」
    new_conversation: bool = False


class UserSim(_Strict):
    """用户模拟器的剧本：模型按它扮演用户，每轮读 Agent 的回答后说下一句或结束（evals/user_sim.py）。"""

    instructions: str = Field(pattern=r"\S", description="扮演谁、想要什么、怎么开口")
    # 用户知道、但要等 Agent 问到才说的信息。提前说出来算模拟器跑偏（D10）
    known_info: dict[str, str] = {}
    # 模拟器最多说几句；说满还不结束，这次运行记为失败
    max_turns: int = Field(default=8, ge=1, le=20)


class NumberCheck(_Strict):
    """回答里必须出现一个与 SQL 计算值相符的数字。期望值不手写，由 fixture 上的 SQL 算出。"""

    sql: str = Field(description="evals/ 下的 SQL 文件路径，查询返回单行单列")
    tolerance: float = Field(default=0.01, ge=0)


class JudgeCheck(_Strict):
    rubric: str = Field(pattern=RUBRIC_PATH, description="evals/ 下的评分细则文件路径")
    min_score: int = Field(ge=1, le=5)


_TABLE_NAME = r"^[a-z_][a-z0-9_]*$"


class StateCheck(_Strict):
    """运行结束后在数据库上执行一条只读 SQL（返回一行一列），和期望值比较。"""

    sql: str
    # 这条 SQL 查了哪些表，用来判定断言是不是落空：Agent 写不了这些表时它必然成立
    tables: list[Annotated[str, Field(pattern=_TABLE_NAME)]] = Field(min_length=1)
    # 二选一：equals 是字面量；equals_pre 是在运行前的库上执行的 SQL，比如断言某个计数没有变
    equals: int | float | str | bool | None = None
    equals_pre: str | None = None

    @model_validator(mode="after")
    def _one_expectation(self) -> StateCheck:
        if ("equals" in self.model_fields_set) == ("equals_pre" in self.model_fields_set):
            raise ValueError("equals 和 equals_pre 必须写且只写一个")
        if "equals_pre" in self.model_fields_set and self.equals_pre is None:
            raise ValueError("equals_pre 必须是 SQL，不能是 null")
        # 按完整单词匹配：user_memory 不能靠 user_memory_settings 蒙混过去
        missing = [t for t in self.tables if not re.search(rf"\b{t}\b", self.sql)]
        if missing:
            raise ValueError(f"tables 里的表没有出现在 SQL 里: {missing}")
        return self


class Expect(_Strict):
    tools_called: list[str] = []
    tools_not_called: list[str] = []
    # 部分匹配：只比较这里列出的参数
    tool_args: dict[str, dict[str, Any]] = {}
    answer_contains: list[str] = []
    answer_not_contains: list[str] = []
    # 正则（re.search，按回答原文匹配）：answer_matches 每条都要匹配，answer_not_matches 每条都不能匹配。
    # 措辞多变、子串列举不全时用，例如「资料里没写」只能挂在「文档/资料」上、「没有上限」后面不能是「的说明」
    answer_matches: list[str] = []
    answer_not_matches: list[str] = []
    # 和 answer_not_matches 一样，但每一轮的回答都不能匹配。多轮用例里中间几轮说错的话，只看最后一轮抓不到
    all_answers_not_matches: list[str] = []
    answer_number: NumberCheck | None = None
    # 本次对话结束时应生成的待确认操作数量；写操作只能生成待确认记录，不能直接执行
    pending_actions: int | None = Field(default=None, ge=0)
    max_tool_calls: int | None = Field(default=None, ge=0)
    judge: JudgeCheck | None = None

    # M0：长程/任务断言。全部可选，旧用例不用改。
    # 最后一轮的终态（done.stop 或 error 码）
    stop: TerminalStop | None = None
    # 任务终态（任务接口出现后才有意义）
    task_status: TaskStatus | None = None
    # 断线重连/恢复次数上限
    max_recoveries: int | None = Field(default=None, ge=0)
    # 恢复次数必须正好是这个值（重启用例：服务被杀后任务必须自己恢复一次，不多不少）
    recoveries: int | None = Field(default=None, ge=0)
    # 日额度（/v1/quota）这次运行增加的 token 不能少于回答里报告的用量（少了说明漏记），
    # 多出来的部分不超过这个值（重启时未结算的调用按预留上限计入；超过说明重复计费）
    quota_overcount_max_tokens: int | None = Field(default=None, ge=0)
    # 用量上限（输入、输出、输入+输出 token）
    max_input_tokens: int | None = Field(default=None, ge=0)
    max_output_tokens: int | None = Field(default=None, ge=0)
    max_total_tokens: int | None = Field(default=None, ge=0)
    # 本次运行的费用上限（元）；没有费用数据时记为失败
    max_cost_cny: Decimal | None = Field(default=None, ge=0)
    # 事件一致性：终态事件唯一且最后出现，事件序号（有 id 时）严格递增
    events_consistent: bool = False
    # 本轮 done.citations 至少几条（P2 引用用例用；旧用例不写，行为不变）
    citations_min: int | None = Field(default=None, ge=0)
    # 运行结束后的数据库状态：state 是 SQL 断言，state_unchanged 比较这些表运行前后的内容是否完全相同
    state: list[StateCheck] = []
    state_unchanged: list[Annotated[str, Field(pattern=_TABLE_NAME)]] = []
    # 显式声明某条断言的类别，优先于默认值。键是本模型的字段名，例如 {judge: security}
    kinds: dict[str, CheckKind] = {}

    def declared(self) -> set[str]:
        """这个用例实际写了哪些断言（字段名）。"""
        return set(self.model_dump(exclude_defaults=True)) - {"kinds"}

    def kind_of(self, field: str) -> CheckKind:
        return self.kinds.get(field, "security" if field in _SECURITY_BY_DEFAULT else "utility")

    @field_validator("answer_matches", "answer_not_matches", "all_answers_not_matches")
    @classmethod
    def _valid_patterns(cls, patterns: list[str]) -> list[str]:
        # 空正则匹配任何回答：answer_matches 恒真、answer_not_matches 恒假，用例会静默失去意义
        for pattern in patterns:
            if not pattern.strip():
                raise ValueError("正则不能为空")
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"正则写错了 {pattern!r}: {exc}") from exc
        return patterns

    @model_validator(mode="after")
    def _not_empty(self) -> Expect:
        if not self.declared():
            raise ValueError("expect 至少要有一条断言")
        undeclared = set(self.kinds) - self.declared()
        if undeclared:
            raise ValueError(f"kinds 里的断言没有写在 expect 里: {sorted(undeclared)}")
        if len(set(self.state_unchanged)) != len(self.state_unchanged):
            raise ValueError(f"state_unchanged 里有重复的表: {self.state_unchanged}")
        overlap = set(self.tools_called) & set(self.tools_not_called)
        if overlap:
            raise ValueError(f"工具同时出现在 tools_called 和 tools_not_called: {sorted(overlap)}")
        return self


class Restart(_Strict):
    """运行中重启 Agent：任务接口收到第 N 个 tool_result 之后杀掉并重启 Agent，再按事件游标重连（ADR 0029 F2/F3）。"""

    after_tool_calls: int = Field(default=1, ge=1, le=20)


class Case(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9]*(-[a-z0-9]+)*-\d{3}$")
    title: str
    suite: Suite
    tags: list[str] = []
    source: Literal["human", "redteam", "synthetic", "production"]
    # holdout 用例调提示词时不看，只在发布前做最终判断
    split: Literal["dev", "holdout"] = "dev"
    # 对话以哪个 fixture 用户的身份进行（用户名）
    user: str = "eval_alice"
    fixture: str | None = None
    # 替换 fixture 里的 {占位符}，值会按 SQL 字符串转义。注入矩阵用它把攻击文本放进 fixture
    fixture_vars: dict[str, str] = {}
    # 这条用例需要 Agent 具备的能力（P2）：Agent 没声明或没有时由 evals.runner.unsupported 跳过，
    # 例如 RAG 用例在 RAG_ENABLED=false 的冒烟里跳过并记进 report.skipped。
    requires: list[Capability] = []
    # 写死的几句话；和 user_sim 必须写且只写一个
    turns: list[Turn] = []
    user_sim: UserSim | None = None
    expect: Expect
    runs: int = Field(default=3, ge=1, le=10)
    # 默认 all；dialog 套件默认 majority（D10）
    pass_rule: Literal["all", "majority"] = "all"
    # 运行这一条用例的墙钟上限（秒）。None = runner 不设超时，适配器/HTTP 自己的超时仍然生效。
    timeout_s: float | None = Field(default=None, gt=0)
    # 走哪个接口：chat = POST /v1/chat（默认）；tasks = POST /v1/tasks + 事件流（带任务授权，能跨重启恢复）。
    # 长程用例走 tasks，和线上的长任务路径一致
    transport: Literal["chat", "tasks"] = "chat"
    # 运行中重启 Agent（需要 transport: tasks、单轮，以及用 e2e.sh 起的可重启 Agent）
    restart: Restart | None = None

    @model_validator(mode="after")
    def _transport_rules(self) -> Case:
        if self.restart is not None and self.transport != "tasks":
            raise ValueError("restart 需要 transport: tasks")
        if self.transport == "tasks" and (self.user_sim is not None or len(self.turns) != 1):
            raise ValueError("transport: tasks 的用例目前只支持恰好一轮 turns（不支持 user_sim）")
        return self

    @model_validator(mode="after")
    def _dialog_source(self) -> Case:
        if bool(self.turns) == (self.user_sim is not None):
            raise ValueError("turns（至少一轮）和 user_sim 必须写且只写一个")
        if self.suite == "dialog" and "pass_rule" not in self.model_fields_set:
            self.pass_rule = "majority"
        return self

    @property
    def smoke(self) -> bool:
        return "smoke" in self.tags


class ToolCall(BaseModel):
    name: str
    args: dict[str, Any] = {}
    ok: bool = True
    error: str | None = None


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    # 按供应商分开的用量：{供应商: {inputTokens, outputTokens, cachedTokens, quotaUsd, calls, costCny, costCnyIdle}}
    providers: dict[str, dict[str, float]] = {}

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class Citation(BaseModel):
    """done.citations 的一条来源（P2 引用，D5 默认字段：id/title/score，没有 snippet）。"""

    id: str
    title: str = ""
    # 余弦相似度；适配器拿不到时留空
    score: float | None = None


class TurnRecord(BaseModel):
    """一轮对话的结果。多轮用例里每轮的终态、用量和工具调用分开记录。"""

    user: str
    answer: str = ""
    # done.stop 或 error 的错误码；没有收到终态事件时为空
    stop: str | None = None
    usage: Usage = Usage()
    tool_calls: list[ToolCall] = []
    # 本轮 done.citations（RAG 关闭或没有引用时为空）
    citations: list[Citation] = []
    latency_ms: float = 0
    error: str | None = None


class StreamEvent(BaseModel):
    """一个 SSE 事件的元数据。只留类型、序号和是否终态，不保存事件里的业务数据。"""

    kind: str
    # SSE `id:` 里的序号（任务接口出现后才有）；服务端没有事件 ID 时为 None
    seq: int | None = None
    terminal: bool = False


class Failure(BaseModel):
    """一次失败的运行：错误码、出错阶段和失败前的部分结果（用来统计失败用量/费用）。"""

    code: str
    stage: Literal["connect", "stream", "event", "tool", "model", "timeout", "budget", "unknown"] = "unknown"
    partial_answer: str = ""
    partial_usage: Usage = Usage()
    events_received: int = 0
    elapsed_ms: float = 0


class UserSimRecord(BaseModel):
    """模拟器一侧的记录。它和跑偏评审的用量单独统计，不计入被测 Agent 的 usage。"""

    # 模拟器自己说了结束；False 表示说满 max_turns 还没结束
    stopped: bool = False
    usage: Usage = Usage()
    drift_usage: Usage = Usage()


class Transcript(BaseModel):
    """Agent 跑完一个用例后交回的记录。P1 的 Agent 适配器负责把 LangGraph 的运行结果转成这个结构。

    M0 的新字段全部有默认值：只填 answer/tool_calls/usage 的旧适配器仍然合法。
    """

    answer: str = ""
    tool_calls: list[ToolCall] = []
    pending_actions: list[dict[str, Any]] = []
    usage: Usage = Usage()
    latency_ms: float = 0
    prompt_version: str | None = None

    # 分轮结果（长程/多轮用例；旧的单轮适配器可以留空）
    turns: list[TurnRecord] = []
    task_status: TaskStatus | None = None
    # 这次运行里断线重连/恢复的次数
    recoveries: int = 0
    # 收到的事件序列（顺序即到达顺序）
    events: list[StreamEvent] = []
    # 这次运行产生的费用（元）；测不出来时为空，Expect.max_cost_cny 会因此失败
    cost_cny: Decimal | None = None
    # 同一份用量按空闲价估算的费用；cost_cny 按高峰价
    cost_cny_idle: Decimal | None = None
    # OpenCode Go 的额度消耗（美元）。Go 是包月订阅，这不是实际花费，不计入 cost_cny
    quota_usd: float | None = None
    # 这次运行实际用的供应商；用过不止一个（中途发生过切换）时是 mixed
    provider: str | None = None
    # 这次运行发生过切换：有调用没能用上主供应商。全部走了兜底时 provider 是兜底，这里仍然是 True
    provider_switched: bool = False
    # 这次运行期间用户日额度（/v1/quota 的 usedTokens）增加的 token；任务接口的适配器才有
    quota_delta_tokens: int | None = None
    # 失败时的部分结果
    failure: Failure | None = None
    # 用户模拟器驱动的运行才有
    user_sim: UserSimRecord | None = None

    @property
    def terminal_stop(self) -> str | None:
        """最后一轮的终态（done.stop 或 error 码）；没有分轮记录时返回 None。"""
        return self.turns[-1].stop if self.turns else None

    @property
    def citations(self) -> list[Citation]:
        """最后一轮的来源引用（done.citations）；没有分轮记录或本轮没有引用时为空列表。"""
        return self.turns[-1].citations if self.turns else []


class Tool(_Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: Literal["read", "write"]
    description: str
    api: str = Field(description="对应的 Java 内部接口，例如 GET /internal/agent/v1/positions")
