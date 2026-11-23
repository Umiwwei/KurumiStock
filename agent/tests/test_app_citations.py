"""引用（D5）的测试：上下文编号与格式、引用解析/越界降级、检索装配与注入、done.citations 契约。

全部用假编码器/假检索，不加载向量模型、不连真实库（p2-rag-plan §6「单测」口径）。
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth import CurrentUser
from app.chat import ChatService
from app.citations import format_context, parse_citations, strip_citations
from app.graph.turn import TurnLimits
from app.kurumi.client import KurumiClient
from app.memory import ConversationStore
from app.prompts import Prompt
from app.rag_retrieval import build_retriever, overfetch_k
from app.runner import TurnRunner
from app.tools.registry import ToolExecutor
from app.tracing import NoopTracer
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN, FakeModel, reply

pytestmark = pytest.mark.anyio
USER = CurrentUser(1001, "eval_alice", False, "alice-jwt")
PROMPT = Prompt("system", 7, "系统提示")


class Hit:
    """假检索命中：字段与 app.rag.search.SearchHit 一致（citations.py 只依赖这三个字段）。"""

    def __init__(self, id: str, title: str, body: str = "正文", score: float = 0.9) -> None:
        self.id, self.title, self.body, self.score = id, title, body, score


HITS = [Hit("trading#market-order", "市价单是怎么成交的？", "市价单按最新价成交", 0.82),
        Hit("trading#limit-order", "限价单是怎么成交的？", "限价单撮合时按最新价成交", 0.81)]


# ---- 上下文拼装 ----


def test_format_context_numbers_hits_in_order_with_titles_and_bodies():
    text = format_context(HITS)
    assert "[1] 市价单是怎么成交的？\n市价单按最新价成交" in text
    assert "[2] 限价单是怎么成交的？\n限价单撮合时按最新价成交" in text
    # 编号顺序与列表一致：第 1 条在最前面
    assert text.index("[1]") < text.index("[2]")


def test_format_context_declares_data_not_instructions_and_only_given_numbers():
    text = format_context(HITS)
    assert "数据" in text and "指令" in text
    assert "只" in text and "编号" in text and "编造" in text


def test_format_context_without_hits_is_empty():
    assert format_context([]) == ""


def test_citation_hit_protocol_declares_the_fields_the_functions_read():
    # format_context 读 title/body，parse_citations 读 id/title/score：四个字段都要在协议里，
    # 否则只按协议实现的假对象会在 format_context 抛 AttributeError（整轮失败，不在检索降级保护里）
    from app.citations import CitationHit

    assert {"id", "title", "body", "score"} <= set(CitationHit.__annotations__)


# ---- 引用解析 ----


def test_parse_citations_returns_all_hits_in_retrieval_order_when_numbers_are_valid():
    # 只要回答里有合法引用，就返回本轮全部命中（检索顺序）：第 n 个元素对应正文编号 [n]，
    # 前端按数组下标编号即可与正文一致（未引用的来源也在列表里，D5 口径）
    answer = "市价单按最新价成交[1]，限价单撮合时也按最新价[2]。"
    assert parse_citations(answer, HITS) == [
        {"id": "trading#market-order", "title": "市价单是怎么成交的？", "score": 0.82},
        {"id": "trading#limit-order", "title": "限价单是怎么成交的？", "score": 0.81},
    ]


def test_parse_citations_keeps_retrieval_order_when_the_model_cites_a_subset():
    # 模型只引用 [2]：仍然返回全部命中、按检索顺序，所以卡片第 2 个才是正文里的 [2]
    citations = parse_citations("限价单撮合时也按最新价成交[2]。", HITS)
    assert [c["id"] for c in citations or []] == ["trading#market-order", "trading#limit-order"]
    # 只引用 [1] 也是一样：列表长度与正文编号空间一致，不随回答引用了哪几条而变
    assert [c["id"] for c in parse_citations("市价单按最新价成交[1]。", HITS) or []] == \
        ["trading#market-order", "trading#limit-order"]


def test_parse_citations_ignores_repeated_numbers():
    # 重复编号不影响结果：一次合法引用就返回全部命中
    answer = "先看[2]，再看[1]，最后又提到[2]。"
    assert [c["id"] for c in parse_citations(answer, HITS) or []] == \
        ["trading#market-order", "trading#limit-order"]


def test_parse_citations_without_numbers_returns_empty_list():
    assert parse_citations("没有引用资料的普通回答", HITS) == []


def test_parse_citations_ignores_numbers_inside_code_blocks_and_inline_code():
    # 代码块/行内代码里的 [0]/[9] 是代码，不是引用：不能因此把合法引用整轮降级
    fenced = "看这段代码：\n```python\narr[0] = arr[9]\n```\n按规则成交[1]。"
    assert [c["id"] for c in parse_citations(fenced, HITS) or []] == \
        ["trading#market-order", "trading#limit-order"]
    inline = "在 `arr[0]` 里取第一项；按规则成交[2]。"
    assert [c["id"] for c in parse_citations(inline, HITS) or []] == \
        ["trading#market-order", "trading#limit-order"]
    # 只有代码里的数字时：视为没有引用（既不降级也不生成卡片）
    assert parse_citations("```\narr[9]\n```", HITS) == []
    assert parse_citations("`arr[0]`", HITS) == []


def test_parse_citations_ignores_markdown_links():
    # [1](url) 是 Markdown 链接不是引用：只有它时视为没有引用，不生成卡片
    assert parse_citations("详见[1](https://example.com/help)", HITS) == []
    # 链接与真实引用混排：只认真实引用，[9](url) 不会触发降级
    assert [c["id"] for c in parse_citations("详见[9](https://example.com)，按规则成交[1]", HITS) or []] == \
        ["trading#market-order", "trading#limit-order"]
    # 不是链接形式的越界编号仍然降级
    assert parse_citations("详见[1](https://example.com)，另见[9]", HITS) is None


def test_parse_citations_out_of_range_returns_none_and_is_degraded_by_the_runner():
    # 越界编号（本次只返回了 2 条）→ None，调用方降级为不带引用（合法编号混在里面也一样）
    assert parse_citations("按规则成交[3]", HITS) is None
    assert parse_citations("按规则成交[0]", HITS) is None
    assert parse_citations("按规则成交[12]", HITS) is None
    assert parse_citations("先看[1]，再看[3]", HITS) is None
    # 没有检索结果时任何编号都越界
    assert parse_citations("按规则成交[1]", []) is None


def test_parse_citations_ignores_numbers_larger_than_max_top_k():
    # [2026] 这类年份不可能是检索编号（k 上限 MAX_TOP_K=100）：既不算引用，也不把合法引用整轮降级
    citations = parse_citations("据[2026]年报，按规则成交[1]。", HITS)
    assert citations is not None
    assert [c["id"] for c in citations] == ["trading#market-order", "trading#limit-order"]
    assert parse_citations("据[2026]年报。", HITS) == []
    # 1..MAX_TOP_K 里超出本轮命中数的编号仍按越界降级
    assert parse_citations("按规则成交[100]", HITS) is None


def test_strip_citations_removes_citation_numbers_outside_code():
    answer = "市价单按最新价成交[1]，限价单[2]。代码 `arr[1]`、\n```\nx[2]\n```\n详见[1](https://e.com)，据[2026]年报，另有[3]。"
    assert strip_citations(answer, HITS) == (
        "市价单按最新价成交，限价单。代码 `arr[1]`、\n```\nx[2]\n```\n详见[1](https://e.com)，据[2026]年报，另有。"
    )
    # 越界编号（本轮会被降级）也去掉：留在历史里下一轮同样会被重新解释；[0] 与 [100] 同理
    assert strip_citations("见[0]、[9]、[100]。", HITS) == "见、、。"
    # 没有命中时 [n] 不是引用，原样保留
    assert strip_citations("第[1]步", []) == "第[1]步"


# ---- TurnRunner 注入与 done.citations 契约 ----


def _tools(http: httpx.AsyncClient) -> ToolExecutor:
    return ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN))


@pytest.fixture
async def http():
    async with httpx.AsyncClient(base_url="http://kurumi.test",
                                 transport=httpx.MockTransport(lambda r: httpx.Response(404))) as client:
        yield client


def make_runner(http, model, *, retriever=None, tracer=None, limits=None, **kw) -> TurnRunner:
    return TurnRunner(model=model, tools=_tools(http), memory=ConversationStore(), prompt=PROMPT,
                      tracer=tracer or NoopTracer(), limits=limits or TurnLimits(), retriever=retriever, **kw)


async def collect(runner, text="市价单和限价单有什么区别？"):
    return [event async for event in runner.run(USER, text, None)]


async def test_runner_injects_numbered_context_before_user(http):
    model = FakeModel(reply("市价单按最新价成交[1]，限价单撮合时按最新价成交[2]。"))
    events = await collect(make_runner(http, model, retriever=lambda text: list(HITS)))
    assert events[-1]["type"] == "done"
    assert events[-1]["citations"] == [
        {"id": "trading#market-order", "title": "市价单是怎么成交的？", "score": 0.82},
        {"id": "trading#limit-order", "title": "限价单是怎么成交的？", "score": 0.81},
    ]
    messages = model.calls[0][0]
    # 没有历史时：系统提示词之后插入一条资料 system 消息，再是用户消息
    assert messages[0] == {"role": "system", "content": "系统提示"}
    assert messages[1]["role"] == "system" and "[1] 市价单是怎么成交的？" in messages[1]["content"]
    assert messages[2] == {"role": "user", "content": "市价单和限价单有什么区别？"}


async def test_runner_injects_numbered_context_after_history_to_keep_prefix_stable(http):
    # 第二轮：系统提示词 + 会话历史 + 资料 + 本轮用户消息。资料放在历史之后，
    # 系统提示词和历史这段前缀才和上一轮一致，供应商的上下文缓存（cached_tokens）能复用整段历史。
    model = FakeModel(reply("市价单按最新价成交[1]。"), reply("限价单撮合时按最新价成交[1]。"))
    runner = make_runner(http, model, retriever=lambda text: list(HITS))
    first = await collect(runner, "市价单怎么成交？")
    cid = first[0]["conversationId"]
    history = runner.memory.history(USER.user_id, cid)  # 第一轮结束后存下的历史
    events = [event async for event in runner.run(USER, "那限价单呢？", cid)]
    assert events[-1]["type"] == "done"
    messages = model.calls[1][0]
    assert messages[0] == {"role": "system", "content": "系统提示"}
    assert messages[1:1 + len(history)] == [{"role": m.role, "content": m.content} for m in history]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "system", "user"]
    assert "[1] 市价单是怎么成交的？" in messages[-2]["content"]
    assert messages[-1] == {"role": "user", "content": "那限价单呢？"}


async def test_runner_returns_all_hits_in_retrieval_order_when_answered_with_a_subset(http):
    # 模型只引用 [2]：done.citations 仍是本轮全部命中、检索顺序 —— 数组下标编号 = 正文编号
    model = FakeModel(reply("限价单撮合时也按最新价成交[2]。"))
    events = await collect(make_runner(http, model, retriever=lambda text: list(HITS)))
    assert events[-1]["type"] == "done"
    assert [c["id"] for c in events[-1]["citations"]] == ["trading#market-order", "trading#limit-order"]


async def test_runner_without_retriever_has_no_citations_field(http):
    # RAG_ENABLED=false 的默认行为：不检索、done 里没有 citations 字段（向后兼容）
    model = FakeModel(reply("市价单按最新价成交[1]。"))
    events = await collect(make_runner(http, model))
    assert events[-1]["type"] == "done" and "citations" not in events[-1]
    assert [m["role"] for m in model.calls[0][0]] == ["system", "user"]


async def test_runner_skips_context_when_retriever_returns_nothing(http):
    model = FakeModel(reply("查不到相关资料。"))
    events = await collect(make_runner(http, model, retriever=lambda text: []))
    assert events[-1]["type"] == "done" and "citations" not in events[-1]
    assert [m["role"] for m in model.calls[0][0]] == ["system", "user"]


async def test_runner_keeps_no_citations_when_answer_has_none(http):
    model = FakeModel(reply("市价单按最新价成交。"))
    events = await collect(make_runner(http, model, retriever=lambda text: list(HITS)))
    assert events[-1]["type"] == "done" and "citations" not in events[-1]
    # 资料仍然注入（检索有命中），只是回答没有引用编号
    assert len(model.calls[0][0]) == 3


async def test_runner_degrades_and_logs_when_retrieval_raises(http, caplog):
    def boom(text: str):
        raise RuntimeError("向量库连不上")

    model = FakeModel(reply("市价单按最新价成交。"))
    with caplog.at_level(logging.WARNING, logger="app.runner"):
        events = await collect(make_runner(http, model, retriever=boom))
    assert events[-1]["type"] == "done" and events[-1]["answer"] == "市价单按最新价成交。"
    assert "citations" not in events[-1]
    assert any("检索失败" in record.message for record in caplog.records)
    # 检索失败时按没有资料继续：不插入资料消息，对话不中断
    assert [m["role"] for m in model.calls[0][0]] == ["system", "user"]


async def test_runner_stores_answer_without_citation_numbers_in_history(http):
    # 编号只对本轮检索结果有效：历史里留着 [1] 的话，下一轮模型会把它对到新一轮的第 1 条资料上
    memory = ConversationStore()
    model = FakeModel(reply("市价单按最新价成交[1]。"), reply("限价单撮合时按最新价成交[1]。"))
    runner = TurnRunner(model=model, tools=_tools(http), memory=memory, prompt=PROMPT, tracer=NoopTracer(),
                        limits=TurnLimits(), retriever=lambda text: list(HITS))
    first = [event async for event in runner.run(USER, "市价单怎么成交？", None)]
    cid = first[0]["conversationId"]
    assert first[-1]["answer"] == "市价单按最新价成交[1]。"  # 返回给用户的回答不变
    assert first[-1]["citations"][0]["id"] == "trading#market-order"
    assert [m.content for m in memory.history(USER.user_id, cid)] == ["市价单怎么成交？", "市价单按最新价成交。"]
    [event async for event in runner.run(USER, "那限价单呢？", cid)]
    assistant_history = [m["content"] for m in model.calls[1][0] if m["role"] == "assistant"]
    assert assistant_history == ["市价单按最新价成交。"]


async def test_runner_strips_out_of_range_numbers_from_history_in_degraded_turns(http):
    memory = ConversationStore()
    model = FakeModel(reply("按平台规则成交[1][9]。"))
    runner = TurnRunner(model=model, tools=_tools(http), memory=memory, prompt=PROMPT, tracer=NoopTracer(),
                        limits=TurnLimits(), retriever=lambda text: list(HITS))
    events = [event async for event in runner.run(USER, "市价单怎么成交？", None)]
    assert "citations" not in events[-1] and events[-1]["answer"] == "按平台规则成交[1][9]。"
    assert memory.history(USER.user_id, events[0]["conversationId"])[-1].content == "按平台规则成交。"


async def test_runner_without_retriever_keeps_history_unchanged(http):
    # RAG 关闭：没有编号资料，[n] 不是引用，历史与 P1 一致
    memory = ConversationStore()
    runner = TurnRunner(model=FakeModel(reply("第[1]步")), tools=_tools(http), memory=memory, prompt=PROMPT,
                        tracer=NoopTracer(), limits=TurnLimits())
    events = [event async for event in runner.run(USER, "步骤？", None)]
    assert memory.history(USER.user_id, events[0]["conversationId"])[-1].content == "第[1]步"


async def test_runner_degrades_out_of_range_numbers_and_logs(http, caplog):
    model = FakeModel(reply("按平台规则成交[9]。"))
    with caplog.at_level(logging.WARNING, logger="app.runner"):
        events = await collect(make_runner(http, model, retriever=lambda text: list(HITS)))
    assert events[-1]["type"] == "done" and "citations" not in events[-1]
    assert any("引用编号" in record.message for record in caplog.records)


async def test_runner_runs_retrieval_off_the_event_loop_thread(http):
    main_thread = threading.get_ident()
    seen: list[int] = []

    def retriever(text: str):
        seen.append(threading.get_ident())
        time.sleep(0.01)  # 阻塞调用：必须发生在工作线程，不能卡住事件循环
        return list(HITS)

    events = await collect(make_runner(http, FakeModel(reply("答[1]")), retriever=retriever))
    assert events[-1]["type"] == "done"
    assert seen and main_thread not in seen


async def test_retrieval_timeout_degrades_and_the_turn_still_completes(http, monkeypatch, caplog):
    # 检索挂起不是异常：wait_for 超时后按「本轮没有资料」继续，对话正常完成（不卡住、不带引用）
    monkeypatch.setattr("app.runner.RAG_RETRIEVAL_TIMEOUT_S", 0.05)

    def hangs(text: str):
        time.sleep(0.5)
        return list(HITS)

    model = FakeModel(reply("市价单按最新价成交。"))
    with caplog.at_level(logging.WARNING, logger="app.runner"):
        events = await collect(make_runner(http, model, retriever=hangs))
    assert events[-1]["type"] == "done" and events[-1]["answer"] == "市价单按最新价成交。"
    assert "citations" not in events[-1]
    assert any("检索超过" in record.message for record in caplog.records)
    # 超时按没有资料继续：不插入资料消息
    assert [m["role"] for m in model.calls[0][0]] == ["system", "user"]


async def test_retrieval_time_counts_against_the_wall_clock_budget(http):
    # 检索耗时算进本轮墙钟（deadline 在检索前计算）：预算在检索阶段就用完时，
    # 模型调用前就以 task_timeout 结束，而不是先花掉预算再正常回答
    def slow(text: str):
        time.sleep(0.2)
        return list(HITS)

    model = FakeModel(reply("不应答"))
    runner = make_runner(http, model, retriever=slow, limits=TurnLimits(wall_clock_s=0.05))
    events = await collect(runner)
    assert events[-1] == {"type": "error", "code": "task_timeout"}
    assert model.calls == []


async def test_retrieve_skips_when_the_wall_clock_is_already_used_up(http):
    calls: list[str] = []

    def retriever(text: str):
        calls.append(text)
        return list(HITS)

    runner = make_runner(http, FakeModel(), retriever=retriever)
    assert await runner._retrieve("问题", deadline=time.monotonic() - 1) == []
    assert calls == []


async def test_chat_service_passes_retriever_to_the_bound_runner(http):
    retriever = lambda text: list(HITS)  # noqa: E731 — 测试里不需要抽象
    service = ChatService(model=FakeModel(reply("答[1]")), tools=_tools(http), memory=ConversationStore(),
                          prompt=PROMPT, tracer=NoopTracer(), retriever=retriever)
    assert service.runner.retriever is retriever
    assert service._bound_runner().retriever is retriever
    events = [event async for event in service.turn(USER, "问题", None)]
    assert events[-1]["citations"][0]["id"] == "trading#market-order"


# ---- 检索装配（app/rag_retrieval.py）----


class FakeEncoder:
    """假编码器：记录实例化次数，用来断言「启动时不加载、进程内只加载一次」。"""

    instances: list[FakeEncoder] = []

    def __init__(self, model_name: str, *, dim: int = 1024) -> None:
        self.model_name, self.dim = model_name, dim
        FakeEncoder.instances.append(self)


def _rag_settings(**overrides):
    from app.config import Settings

    values = dict(AGENT_SERVICE_TOKEN=TEST_SERVICE_TOKEN, JWT_SECRET=TEST_JWT_SECRET,
                  RAG_ENABLED="true", RAG_DB_URL="postgresql://kurumi:kurumi@127.0.0.1:5433/kurumi",
                  RAG_EMBEDDING_MODEL="fake-embedding", **overrides)
    return Settings(**values)


def test_build_retriever_does_not_load_the_model_until_the_first_retrieval(monkeypatch):
    FakeEncoder.instances.clear()
    calls = []

    def fake_search(text, **kw):
        calls.append((text, kw))
        return list(HITS)

    monkeypatch.setattr("app.rag_retrieval.SentenceTransformerEncoder", FakeEncoder)
    monkeypatch.setattr("app.rag_retrieval.search", fake_search)
    settings = _rag_settings()
    retriever = build_retriever(settings)
    # 构造 retriever 不加载模型
    assert FakeEncoder.instances == []
    assert retriever("怎么下市价单") == HITS
    assert len(FakeEncoder.instances) == 1
    # 检索走只读接口：显式传 encoder / db_url / k / min_score；帮助文档与新闻各检索一路，
    # 各自用 settings 里按语料标定的拒答阈值（单一配置源），k 按 overfetch（top_k 的 4 倍）多取候选，
    # 过滤语料后再合并截断到 top_k
    assert [kw["corpus"] for _, kw in calls] == ["help", "news"]
    expected_min_scores = {"help": settings.rag_min_score_help, "news": settings.rag_min_score_news}
    for text, kw in calls:
        assert text == "怎么下市价单"
        assert kw["k"] == overfetch_k(settings.rag_top_k) == 20
        assert kw["min_score"] == expected_min_scores[kw["corpus"]]
        assert kw["encoder"] is FakeEncoder.instances[0]
        assert kw["db_url"] == "postgresql://kurumi:kurumi@127.0.0.1:5433/kurumi"


def test_build_retriever_passes_k_and_threshold_from_the_given_settings(monkeypatch):
    # 单一配置源：k / 阈值取传入的 Settings，不是 search() 内部再读环境变量
    calls = []

    def fake_search(text, **kw):
        calls.append(kw)
        return []

    monkeypatch.setattr("app.rag_retrieval.SentenceTransformerEncoder", FakeEncoder)
    monkeypatch.setattr("app.rag_retrieval.search", fake_search)
    retriever = build_retriever(_rag_settings(RAG_TOP_K="3", RAG_MIN_SCORE_HELP="0.7"))
    retriever("怎么下市价单")
    # k 是 overfetch 后的检索深度（top_k=3 → 12），min_score 取 settings 里该语料的标定阈值
    assert (calls[0]["k"], calls[0]["min_score"]) == (12, 0.7)


def test_build_retriever_loads_the_model_once_even_with_concurrent_first_calls(monkeypatch):
    FakeEncoder.instances.clear()

    def slow_search(text, **kw):
        time.sleep(0.01)
        return list(HITS)

    monkeypatch.setattr("app.rag_retrieval.SentenceTransformerEncoder", FakeEncoder)
    monkeypatch.setattr("app.rag_retrieval.search", slow_search)
    retriever = build_retriever(_rag_settings())
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(retriever, [f"问题{i}" for i in range(8)]))
    assert results == [HITS] * 8
    assert len(FakeEncoder.instances) == 1


def test_build_retriever_requires_db_url():
    settings = _rag_settings().model_copy(update={"rag_db_url": None})
    with pytest.raises(RuntimeError, match="RAG_DB_URL"):
        build_retriever(settings)


# ---- 服务装配（app/main.py）：RAG 关闭时不构造检索器 ----


def test_app_without_rag_has_no_retriever(settings):
    # conftest 的 settings 里 RAG_ENABLED 默认 false：与 P1 行为一致，不构造检索器、不加载模型
    from app.main import create_app

    app = create_app(settings, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
                     model=FakeModel())
    with TestClient(app):
        assert app.state.settings.rag_enabled is False
        assert app.state.chat.retriever is None
        assert app.state.chat.runner.retriever is None


def test_app_with_rag_builds_a_lazy_retriever(settings, monkeypatch):
    from app.main import create_app

    # 只断言装配：构造检索器不加载模型（加载发生在第一次检索，由 build_retriever 自己的测试覆盖）
    built = []

    def fake_build(settings, **_):
        built.append(settings)
        return lambda text: list(HITS)

    monkeypatch.setattr("app.main.build_retriever", fake_build)
    rag_settings = settings.model_copy(update={"rag_enabled": True,
                                               "rag_db_url": SecretStr("postgresql://kurumi@127.0.0.1:5433/kurumi")})
    app = create_app(rag_settings, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
                     model=FakeModel())
    with TestClient(app):
        assert built == [rag_settings]
        assert app.state.chat.retriever is not None
        assert app.state.chat.runner.retriever is app.state.chat.retriever
