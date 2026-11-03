package com.xinwei.kurumistock.memory;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

import java.time.LocalDateTime;
import java.util.List;

/**
 * 长期记忆（P3）的请求和响应体，前端接口和 Agent 内部接口共用。设计见 docs/agent/p3-memory-plan.md §4。
 * 时间都是服务器本地时间（北京时间），不带时区。
 */
public final class MemoryModels {

    public static final String KINDS = "^(profile|fact)$";
    public static final String PROFILE_KEYS = "^(market_focus|risk_preference|experience|answer_style)$";
    public static final String SOURCES = "^(user_explicit|inferred)$";
    public static final int MAX_CONTENT_CHARS = 100;

    private MemoryModels() {
    }

    @Schema(description = "一条记忆：画像字段或一条长期事实")
    public record MemoryItem(
            @Schema(description = "记忆 ID") long id,
            @Schema(description = "profile：画像字段，每个字段一条；fact：长期事实", allowableValues = {"profile", "fact"}) String kind,
            @Schema(description = "画像字段名；事实为空", nullable = true,
                    allowableValues = {"market_focus", "risk_preference", "experience", "answer_style"}) String profileKey,
            @Schema(description = "内容，最多 100 字") String content,
            @Schema(description = "user_explicit：用户明说「记住」；inferred：从对话推断", allowableValues = {"user_explicit", "inferred"}) String source,
            LocalDateTime createdAt,
            @Schema(description = "最近一次新增或修改的时间；事实超过上限时先淘汰最早的") LocalDateTime updatedAt) {
    }

    @Schema(description = "记忆列表：画像在前，其余按更新时间倒序")
    public record MemoryList(
            List<MemoryItem> items,
            @Schema(description = "数据库的当前时间，和 updatedAt 同一个时钟。前端拿它算下一次的 updatedSince，"
                    + "不要用浏览器的时钟（时区和时钟偏差会漏掉刚记下的内容）") LocalDateTime serverTime) {
    }

    @Schema(description = "用户级记忆设置。默认开启，但用户看过一次性说明（noticeAcknowledgedAt 不为空）之前不会记任何东西")
    public record MemorySettings(
            @Schema(description = "是否开启记忆；关闭后不抽取、不注入") boolean enabled,
            @Schema(description = "用户看过记忆说明的时间；为空表示还没看过", nullable = true) LocalDateTime noticeAcknowledgedAt) {
    }

    @Schema(description = "修改记忆设置")
    public record MemorySettingsUpdate(
            @Schema(description = "是否开启记忆") @NotNull Boolean enabled,
            @Schema(description = "关闭时是否同时删除全部记忆；只能和 enabled=false 一起用", nullable = true) Boolean deleteAll) {
    }

    @Schema(description = "Agent 读取本人记忆：每轮开始前注入、每轮结束后作为抽取器的输入")
    public record MemorySnapshot(
            @Schema(description = "是否开启记忆") boolean enabled,
            @Schema(description = "用户是否看过记忆说明；没看过时不抽取") boolean noticeAcknowledged,
            @Schema(description = "本人全部记忆；关闭记忆时为空列表，防止被注入") List<MemoryItem> items) {
    }

    @Schema(description = "抽取结果里的一条：画像字段（按 profileKey 覆盖）或一条事实（带 id 是改已有的，不带是新增）")
    public record MemoryUpsert(
            @Schema(allowableValues = {"profile", "fact"}) @NotNull @Pattern(regexp = KINDS) String kind,
            @Schema(description = "画像字段名；事实不传", nullable = true,
                    allowableValues = {"market_focus", "risk_preference", "experience", "answer_style"})
            @Pattern(regexp = PROFILE_KEYS) String profileKey,
            @Schema(description = "内容，1–100 字") @NotBlank @Size(min = 1, max = MAX_CONTENT_CHARS) String content,
            @Schema(allowableValues = {"user_explicit", "inferred"}) @NotNull @Pattern(regexp = SOURCES) String source,
            @Schema(description = "要修改的已有事实的 ID；画像不传", nullable = true) Long id) {
    }

    @Schema(description = "写入一轮的抽取结果。先删除，再写入，最后按上限淘汰最早更新的事实")
    public record MemoryWriteRequest(
            @Schema(description = "新增或修改，最多 40 条") @NotNull @Size(max = 40) List<@Valid @NotNull MemoryUpsert> upserts,
            @Schema(description = "要删除的记忆 ID，最多 60 个") @NotNull @Size(max = 60) List<@NotNull Long> deletes,
            @Schema(description = "来自哪个会话，只用于追溯", nullable = true)
            @Size(min = 1, max = 64) @Pattern(regexp = "^[A-Za-z0-9_-]+$") String conversationId) {
    }

    @Schema(description = "写入结果。用同一个 Idempotency-Key 重放时返回第一次涉及的 ID，written 按 ID 取当前内容（之后被删掉的不返回）")
    public record MemoryWriteResult(
            @Schema(description = "这次新增或修改后的记忆") List<MemoryItem> written,
            @Schema(description = "删掉的记忆 ID") List<Long> deleted,
            @Schema(description = "因为事实超过上限被淘汰的记忆 ID") List<Long> evicted,
            @Schema(description = "不存在或不属于本人、因此没有处理的 ID（删除或修改）") List<Long> ignored) {
    }
}
