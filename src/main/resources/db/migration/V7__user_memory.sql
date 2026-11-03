-- P3 长期记忆（docs/agent/p3-memory-plan.md §3.1 D1/D4/D5/D9、§4.1）。
-- 记忆是用户数据：只由 Java 读写，所有查询和删除都带 user_id；用户删除时级联删除。不改现有表。

-- 画像（kind = profile，每个字段一条，新值覆盖旧值）与长期记忆事实（kind = fact，每人最多 30 条）
CREATE TABLE user_memory (
    memory_id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id                INT          NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    kind                   VARCHAR(16)  NOT NULL CHECK (kind IN ('profile', 'fact')),
    -- 画像字段，和 agent/app/memory_extract.py 的 PROFILE_KEYS 一致
    profile_key            VARCHAR(32)  CHECK (profile_key IN ('market_focus', 'risk_preference', 'experience', 'answer_style')),
    content                VARCHAR(100) NOT NULL CHECK (btrim(content) <> ''),
    -- user_explicit：用户明说「记住」；inferred：抽取器从对话推断（§3.3 第 1 条）
    source                 VARCHAR(16)  NOT NULL CHECK (source IN ('user_explicit', 'inferred')),
    -- 事实规范化文本（去空白和标点、小写）的 SHA-256，同一个人的同一条事实只存一份
    content_hash           CHAR(64),
    -- 来自哪个会话，只用于追溯。会话在 Agent 进程内存里，会被淘汰，所以不是外键
    source_conversation_id VARCHAR(64),
    created_at             TIMESTAMP    NOT NULL DEFAULT now(),
    updated_at             TIMESTAMP    NOT NULL DEFAULT now(),
    CHECK ((kind = 'profile') = (profile_key IS NOT NULL)),
    CHECK ((kind = 'fact') = (content_hash IS NOT NULL))
);

CREATE UNIQUE INDEX user_memory_profile_key ON user_memory (user_id, profile_key) WHERE kind = 'profile';
CREATE UNIQUE INDEX user_memory_fact_hash ON user_memory (user_id, content_hash) WHERE kind = 'fact';
-- 列表按更新时间排序、「已记住」提示按更新时间过滤、超过上限时淘汰最早更新的事实
CREATE INDEX user_memory_user_updated ON user_memory (user_id, updated_at);

-- 用户级记忆设置（D4）。没有行等于「开启、未告知」；未告知时 Agent 不抽取、写接口拒绝写入
CREATE TABLE user_memory_settings (
    user_id                INT       PRIMARY KEY REFERENCES users (user_id) ON DELETE CASCADE,
    enabled                BOOLEAN   NOT NULL DEFAULT true,
    notice_acknowledged_at TIMESTAMP,
    updated_at             TIMESTAMP NOT NULL DEFAULT now()
);

-- 记忆写接口的幂等键（ADR 0003：写接口必须带 Idempotency-Key；维护者 2026-11-03 定用单独的表）。
-- 同一个键重放时不再执行、返回第一次涉及的 ID；同一个键配不同请求体时拒绝。只保留 24 小时，写入时顺手清理本人过期的键
CREATE TABLE memory_write_key (
    user_id         INT         NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    idempotency_key VARCHAR(64) NOT NULL,
    request_hash    CHAR(64)    NOT NULL,
    -- 第一次写入涉及的记忆 ID（JSON：written / deleted / evicted / ignored），**不存记忆正文**：用户删除记忆后
    -- 这里不能留副本。处理完成前为 NULL，处理在同一个事务里，所以别人读不到 NULL 的行
    response        TEXT,
    created_at      TIMESTAMP   NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, idempotency_key)
);
