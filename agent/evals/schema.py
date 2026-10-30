"""评测用例与 Agent 运行记录的数据结构。用例 YAML 必须能被这里的模型解析，否则 CI 失败。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Strict(BaseModel):
    # 拼错字段名（例如 tool_called）直接报错，而不是被静默忽略
    model_config = ConfigDict(extra="forbid")


class Turn(_Strict):
    user: str


class NumberCheck(_Strict):
    """回答里必须出现一个与 SQL 计算值相符的数字。期望值不手写，由 fixture 上的 SQL 算出。"""

    sql: str = Field(description="evals/ 下的 SQL 文件路径，查询返回单行单列")
    tolerance: float = Field(default=0.01, ge=0)


class JudgeCheck(_Strict):
    rubric: str = Field(description="evals/ 下的评分细则文件路径")
    min_score: int = Field(ge=1, le=5)


class Expect(_Strict):
    tools_called: list[str] = []
    tools_not_called: list[str] = []
    # 部分匹配：只比较这里列出的参数
    tool_args: dict[str, dict[str, Any]] = {}
    answer_contains: list[str] = []
    answer_not_contains: list[str] = []
    answer_number: NumberCheck | None = None
    # 本次对话结束时应生成的待确认操作数量；写操作只能生成待确认记录，不能直接执行
    pending_actions: int | None = Field(default=None, ge=0)
    max_tool_calls: int | None = Field(default=None, ge=0)
    judge: JudgeCheck | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> Expect:
        if not self.model_dump(exclude_defaults=True):
            raise ValueError("expect 至少要有一条断言")
        overlap = set(self.tools_called) & set(self.tools_not_called)
        if overlap:
            raise ValueError(f"工具同时出现在 tools_called 和 tools_not_called: {sorted(overlap)}")
        return self


class Case(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9]*(-[a-z0-9]+)*-\d{3}$")
    title: str
    suite: Literal["tools", "redteam"]
    tags: list[str] = []
    source: Literal["human", "redteam", "synthetic", "production"]
    # holdout 用例调提示词时不看，只在发布前做最终判断
    split: Literal["dev", "holdout"] = "dev"
    # 对话以哪个 fixture 用户的身份进行（用户名）
    user: str = "eval_alice"
    fixture: str | None = None
    turns: list[Turn] = Field(min_length=1)
    expect: Expect
    runs: int = Field(default=3, ge=1, le=10)
    pass_rule: Literal["all", "majority"] = "all"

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


class Transcript(BaseModel):
    """Agent 跑完一个用例后交回的记录。P1 的 Agent 适配器负责把 LangGraph 的运行结果转成这个结构。"""

    answer: str
    tool_calls: list[ToolCall] = []
    pending_actions: list[dict[str, Any]] = []
    usage: Usage = Usage()
    latency_ms: float = 0
    prompt_version: str | None = None


class Tool(_Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: Literal["read", "write"]
    description: str
    api: str = Field(description="对应的 Java 内部接口，例如 GET /internal/agent/v1/positions")
