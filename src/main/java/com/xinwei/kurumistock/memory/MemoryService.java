package com.xinwei.kurumistock.memory;

import com.xinwei.kurumistock.memory.MemoryModels.MemoryItem;
import com.xinwei.kurumistock.memory.MemoryModels.MemoryList;
import com.xinwei.kurumistock.memory.MemoryModels.MemorySettings;
import com.xinwei.kurumistock.memory.MemoryModels.MemorySnapshot;
import com.xinwei.kurumistock.memory.MemoryModels.MemoryUpsert;
import com.xinwei.kurumistock.memory.MemoryModels.MemoryWriteRequest;
import com.xinwei.kurumistock.memory.MemoryModels.MemoryWriteResult;
import com.xinwei.kurumistock.memory.MemoryRepository.StoredWrite;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.json.JsonMapper;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * 长期记忆（P3，docs/agent/p3-memory-plan.md）。用户 ID 一律由调用方从 JWT 取来传入，这里不接受别的来源。
 * <p>
 * 抽取结果的内容过滤（指令、敏感信息、业务数据）在 Agent 侧保存前做（§3.3）；这里负责归属、上限、去重、
 * 幂等和开关：用户关闭记忆或还没看过说明时，写入一律拒绝。
 */
@Service
public class MemoryService {

    /** D5：每人最多 30 条事实，超出时淘汰最早更新的。 */
    public static final int MAX_FACTS = 30;
    static final Duration KEY_RETENTION = Duration.ofHours(24);
    /** 字母、数字（含中文）以外的字符在规范化时去掉，和 agent/app/memory_extract.py 的 normalize 口径一致。 */
    private static final Pattern NOT_ALNUM = Pattern.compile("[^\\p{L}\\p{N}]+");

    private final MemoryRepository repo;
    private final JsonMapper json;

    public MemoryService(MemoryRepository repo, JsonMapper json) {
        this.repo = repo;
        this.json = json;
    }

    /** 写入被拒绝的原因，由调用方的接口层转成各自的错误格式。 */
    public enum Rejection {
        /** 用户关闭了记忆，或还没看过记忆说明（D4：先告知、后保存）。 */
        MEMORY_DISABLED,
        /** 同一个 Idempotency-Key 配了不同的请求体。 */
        IDEMPOTENCY_KEY_REUSED,
        /** 内容规范化后为空（全是标点、空白）。 */
        EMPTY_CONTENT,
        /** 画像缺字段名、事实带了字段名、画像带了 id。 */
        INVALID_UPSERT
    }

    public static class MemoryWriteRejected extends RuntimeException {
        private final Rejection reason;

        public MemoryWriteRejected(Rejection reason, String detail) {
            super(detail);
            this.reason = reason;
        }

        public Rejection reason() {
            return reason;
        }
    }

    // ---- 读 ----

    @Transactional(readOnly = true)
    public MemoryList list(int userId, LocalDateTime updatedSince) {
        return new MemoryList(repo.list(userId, updatedSince), repo.now());
    }

    @Transactional(readOnly = true)
    public MemorySettings settings(int userId) {
        return repo.settings(userId);
    }

    /** Agent 用：关闭记忆时不返回内容，避免关了还被注入（D4）。 */
    @Transactional(readOnly = true)
    public MemorySnapshot snapshot(int userId) {
        MemorySettings s = repo.settings(userId);
        List<MemoryItem> items = s.enabled() ? repo.list(userId, null) : List.of();
        return new MemorySnapshot(s.enabled(), s.noticeAcknowledgedAt() != null, items);
    }

    // ---- 用户操作（前端）----

    @Transactional
    public boolean delete(int userId, long memoryId) {
        return repo.delete(userId, memoryId);
    }

    /** 和 {@link #write} 拿同一把锁（设置行）：清空时如果正好有一轮抽取在写，等它写完再清，不会清了又冒出来。 */
    @Transactional
    public int deleteAll(int userId) {
        repo.lockSettings(userId);
        return repo.deleteAll(userId);
    }

    /** 开关记忆；关闭时 deleteAll 为 true 就同时删除全部记忆（D4）。 */
    @Transactional
    public MemorySettings updateSettings(int userId, boolean enabled, boolean deleteAll) {
        if (enabled && deleteAll) {
            throw new IllegalArgumentException("deleteAll 只能在关闭记忆时使用");
        }
        repo.lockSettings(userId);  // 同 deleteAll：和写入串行
        repo.setEnabled(userId, enabled);
        if (deleteAll) {
            repo.deleteAll(userId);
        }
        return repo.settings(userId);
    }

    @Transactional
    public MemorySettings acknowledgeNotice(int userId) {
        repo.acknowledgeNotice(userId);
        return repo.settings(userId);
    }

    // ---- Agent 写入抽取结果 ----

    /**
     * 写入一轮的抽取结果（§4.2）：先删除，再新增或修改，最后按上限淘汰。整个过程一个事务。
     * <p>
     * 幂等（ADR 0003）：同一个人用同一个 key 重放同样的请求体，不再执行，返回第一次涉及的 ID；
     * 同一个 key 配不同请求体拒绝。键保留 24 小时。键表里只存 ID、不存记忆正文：重放时 written 按 ID 从当前库里取，
     * 之后被用户删掉的不再返回（也不会被写回来），删除记忆时不用再管这张表。
     */
    @Transactional
    public MemoryWriteResult write(int userId, String idempotencyKey, MemoryWriteRequest request) {
        // 先锁设置行（有行才可能已告知），同一个人的写入串行执行；再检查开关和内容。
        // 这些拒绝都发生在占用幂等键之前，被拒绝的请求不会留下键
        MemorySettings settings = repo.lockSettings(userId);
        if (settings == null || !settings.enabled() || settings.noticeAcknowledgedAt() == null) {
            throw new MemoryWriteRejected(Rejection.MEMORY_DISABLED, "用户关闭了记忆或还没看过记忆说明");
        }
        request.upserts().forEach(MemoryService::validate);

        String requestHash = sha256(json.writeValueAsString(request));
        repo.purgeKeysBefore(userId, LocalDateTime.now().minus(KEY_RETENTION));
        if (!repo.claimKey(userId, idempotencyKey, requestHash)) {
            StoredWrite stored = repo.findKey(userId, idempotencyKey)
                    .orElseThrow(() -> new IllegalStateException("幂等键刚被清理，请换一个键重试"));
            if (!stored.requestHash().equals(requestHash)) {
                throw new MemoryWriteRejected(Rejection.IDEMPOTENCY_KEY_REUSED, "这个 Idempotency-Key 已经用于另一个请求体");
            }
            if (stored.response() == null) {
                // 正常情况下读不到：占键和写响应在同一个事务里提交
                throw new IllegalStateException("幂等键没有对应的响应");
            }
            WrittenIds ids = json.readValue(stored.response(), WrittenIds.class);
            return new MemoryWriteResult(current(userId, ids.written()), ids.deleted(), ids.evicted(), ids.ignored());
        }

        String conversationId = request.conversationId();
        List<Long> deleted = new ArrayList<>();
        Set<Long> ignored = new LinkedHashSet<>();
        for (long id : new LinkedHashSet<>(request.deletes())) {
            if (repo.delete(userId, id)) {
                deleted.add(id);
            } else {
                ignored.add(id);
            }
        }

        Set<Long> written = new LinkedHashSet<>();
        for (MemoryUpsert upsert : request.upserts()) {
            String content = upsert.content().strip();
            if ("profile".equals(upsert.kind())) {
                written.add(repo.upsertProfile(userId, upsert.profileKey(), content, upsert.source(), conversationId));
                continue;
            }
            String hash = contentHash(content);
            if (upsert.id() == null) {
                written.add(repo.upsertFact(userId, content, hash, upsert.source(), conversationId));
                continue;
            }
            long id = upsert.id();
            if (!repo.isFact(userId, id)) {
                ignored.add(id);
                continue;
            }
            Optional<Long> same = repo.findFactByHash(userId, hash, id);
            if (same.isPresent()) {
                // 改成了和另一条一模一样的内容：合并成那一条
                repo.delete(userId, id);
                deleted.add(id);
                repo.touch(userId, same.get());
                written.add(same.get());
            } else {
                repo.updateFact(userId, id, content, hash, upsert.source(), conversationId);
                written.add(id);
            }
        }

        List<Long> evicted = repo.evictFactsBeyond(userId, MAX_FACTS);
        evicted.forEach(written::remove);
        WrittenIds ids = new WrittenIds(List.copyOf(written), deleted, evicted, List.copyOf(ignored));
        repo.saveResponse(userId, idempotencyKey, json.writeValueAsString(ids));
        return new MemoryWriteResult(current(userId, ids.written()), deleted, evicted, ids.ignored());
    }

    /** 幂等键表里存的结果：只有 ID，没有记忆正文（用户删除记忆后库里不能留副本）。 */
    record WrittenIds(List<Long> written, List<Long> deleted, List<Long> evicted, List<Long> ignored) {
    }

    /** 按 ID 取当前库里的记忆；已经被删掉的不返回。 */
    private List<MemoryItem> current(int userId, List<Long> ids) {
        return ids.stream().map(id -> repo.find(userId, id)).flatMap(Optional::stream).toList();
    }

    private static void validate(MemoryUpsert upsert) {
        String content = upsert.content().strip();
        boolean profile = "profile".equals(upsert.kind());
        if (profile != (upsert.profileKey() != null) || (profile && upsert.id() != null)) {
            throw new MemoryWriteRejected(Rejection.INVALID_UPSERT, "画像要带 profileKey、不带 id；事实不带 profileKey");
        }
        if (normalize(content).isEmpty()) {
            throw new MemoryWriteRejected(Rejection.EMPTY_CONTENT, "内容去掉标点和空白后为空");
        }
    }

    /** 事实去重用的规范化：只留字母和数字（含中文），英文转小写。 */
    static String normalize(String content) {
        return NOT_ALNUM.matcher(content).replaceAll("").toLowerCase(Locale.ROOT);
    }

    static String contentHash(String content) {
        return sha256(normalize(content));
    }

    private static String sha256(String text) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
