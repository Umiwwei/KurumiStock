"""RAG 配置（app/config.py）：默认关闭、连接串不泄露、帮助文档阈值已标定、新闻阈值已标定。

配置全部来自环境变量，这里用 monkeypatch 清掉可能存在的 RAG_* 环境变量，断言代码里的默认值。
"""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from app.config import MAX_TOP_K, RagSettings

RAG_ENV_VARS = (
    "RAG_ENABLED",
    "RAG_DB_URL",
    "RAG_TOP_K",
    "RAG_MIN_SCORE_HELP",
    "RAG_MIN_SCORE_NEWS",
    "RAG_EMBEDDING_MODEL",
    "RAG_EMBEDDING_DIM",
)


@pytest.fixture(autouse=True)
def _clean_rag_env(monkeypatch):
    for name in RAG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_rag_defaults_are_off():
    settings = RagSettings()
    assert settings.rag_enabled is False
    assert settings.rag_db_url is None
    assert settings.rag_top_k == 5
    # 帮助文档阈值：T4 用真实索引标定（开发集可回答问题 top1 分数的 5% 分位，p2-rag-plan D4）；
    # 新闻阈值：T7 用新闻 fixture 语料（evals/rag/news/）标定（2026-11-02）
    assert settings.rag_min_score_help == 0.535
    assert settings.rag_min_score_news == 0.5442  # 上线收口按真实 RSS 快照重标（T7 fixture 标定值 0.5842）
    # ADR 0015 定型的向量模型与维度
    assert settings.rag_embedding_model == "Qwen/Qwen3-Embedding-0.6B"
    assert settings.rag_embedding_dim == 1024


def test_rag_top_k_upper_bound(monkeypatch):
    """RAG_TOP_K 与检索接口的 MAX_TOP_K 共用上限（DeepSeek 审阅）。"""
    monkeypatch.setenv("RAG_TOP_K", str(MAX_TOP_K + 1))
    with pytest.raises(ValidationError, match="RAG_TOP_K"):
        RagSettings()


def test_rag_db_url_is_secret(monkeypatch):
    dsn = "postgresql://kurumi:secret-password@localhost:5433/kurumi"
    monkeypatch.setenv("RAG_DB_URL", dsn)
    settings = RagSettings()
    assert isinstance(settings.rag_db_url, SecretStr)
    assert settings.rag_db_url.get_secret_value() == dsn
    # 打印配置、写日志时不能带出密码
    assert "secret-password" not in repr(settings)
    assert "secret-password" not in str(settings)


def test_rag_enabled_requires_db_url(monkeypatch):
    monkeypatch.setenv("RAG_ENABLED", "true")
    with pytest.raises(ValidationError, match="RAG_DB_URL"):
        RagSettings()


def test_rag_enabled_with_db_url(monkeypatch):
    monkeypatch.setenv("RAG_ENABLED", "true")
    monkeypatch.setenv("RAG_DB_URL", "postgresql://kurumi:kurumi@localhost:5433/kurumi")
    settings = RagSettings()
    assert settings.rag_enabled is True
    assert settings.rag_db_url is not None


def test_service_settings_include_rag_defaults(settings):
    """Agent 服务配置继承 RAG 配置，默认不打开（不影响现有对话）。"""
    assert settings.rag_enabled is False
    assert settings.rag_db_url is None
    assert settings.rag_embedding_dim == 1024
