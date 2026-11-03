package com.xinwei.kurumistock.memory;

import com.xinwei.kurumistock.memory.MemoryModels.MemoryItem;
import com.xinwei.kurumistock.memory.MemoryModels.MemorySettings;
import org.jooq.DSLContext;
import org.jooq.Record;
import org.jooq.SelectField;
import org.springframework.stereotype.Repository;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.MEMORY_WRITE_KEY;
import static com.xinwei.kurumistock.jooq.Tables.USER_MEMORY;
import static com.xinwei.kurumistock.jooq.Tables.USER_MEMORY_SETTINGS;
import static org.jooq.impl.DSL.currentLocalDateTime;
import static org.jooq.impl.DSL.condition;
import static org.jooq.impl.DSL.inline;
import static org.jooq.impl.DSL.val;
import static org.jooq.impl.DSL.when;

/**
 * 记忆三张表的读写（V7）。每条语句都带 user_id 条件：按 ID 操作别人的记忆等于操作不存在的记录。
 * <p>
 * {@code ON CONFLICT ... WHERE} 的部分索引谓词一律写成字面量（{@code inline}），不依赖 PostgreSQL 能否从绑定参数
 * 推断出部分唯一索引（pgjdbc 默认执行 5 次后改用服务端预编译）。本地连续 12 次写入，两种写法都正常，这里只是加固。
 */
@Repository
public class MemoryRepository {

    private static final SelectField<?>[] ITEM_FIELDS = {
            USER_MEMORY.MEMORY_ID, USER_MEMORY.KIND, USER_MEMORY.PROFILE_KEY, USER_MEMORY.CONTENT,
            USER_MEMORY.SOURCE, USER_MEMORY.CREATED_AT, USER_MEMORY.UPDATED_AT};

    private final DSLContext dsl;

    public MemoryRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    private static MemoryItem item(Record r) {
        return new MemoryItem(r.get(USER_MEMORY.MEMORY_ID), r.get(USER_MEMORY.KIND), r.get(USER_MEMORY.PROFILE_KEY),
                r.get(USER_MEMORY.CONTENT), r.get(USER_MEMORY.SOURCE), r.get(USER_MEMORY.CREATED_AT),
                r.get(USER_MEMORY.UPDATED_AT));
    }

    /** 本人的记忆：画像在前，其余按更新时间倒序；给了 updatedSince 时只返回在它之后（含）新增或修改的。 */
    public List<MemoryItem> list(int userId, LocalDateTime updatedSince) {
        var m = USER_MEMORY;
        var condition = m.USER_ID.eq(userId);
        if (updatedSince != null) {
            condition = condition.and(m.UPDATED_AT.ge(updatedSince));
        }
        return dsl.select(ITEM_FIELDS).from(m).where(condition)
                .orderBy(when(m.KIND.eq(inline("profile")), inline(0)).otherwise(inline(1)),
                        m.UPDATED_AT.desc(), m.MEMORY_ID.desc())
                .fetch(MemoryRepository::item);
    }

    /** 数据库的当前时间：updated_at 用的是同一个时钟，前端按它算 updatedSince。 */
    public LocalDateTime now() {
        return dsl.select(currentLocalDateTime()).fetchOne(0, LocalDateTime.class);
    }

    public Optional<MemoryItem> find(int userId, long memoryId) {
        return dsl.select(ITEM_FIELDS).from(USER_MEMORY)
                .where(USER_MEMORY.USER_ID.eq(userId).and(USER_MEMORY.MEMORY_ID.eq(memoryId)))
                .fetchOptional(MemoryRepository::item);
    }

    /** 删掉本人的一条记忆；不存在或不是本人的返回 false。 */
    public boolean delete(int userId, long memoryId) {
        return dsl.deleteFrom(USER_MEMORY)
                .where(USER_MEMORY.USER_ID.eq(userId).and(USER_MEMORY.MEMORY_ID.eq(memoryId)))
                .execute() > 0;
    }

    public int deleteAll(int userId) {
        return dsl.deleteFrom(USER_MEMORY).where(USER_MEMORY.USER_ID.eq(userId)).execute();
    }

    /** 画像字段按 (user_id, profile_key) 覆盖。 */
    public long upsertProfile(int userId, String profileKey, String content, String source, String conversationId) {
        var m = USER_MEMORY;
        return dsl.insertInto(m, m.USER_ID, m.KIND, m.PROFILE_KEY, m.CONTENT, m.SOURCE, m.SOURCE_CONVERSATION_ID)
                .values(userId, "profile", profileKey, content, source, conversationId)
                .onConflict(m.USER_ID, m.PROFILE_KEY).where(m.KIND.eq(inline("profile")))  // 部分索引谓词写成字面量，见类注释
                .doUpdate()
                .set(m.CONTENT, content)
                .set(m.SOURCE, source)
                .set(m.SOURCE_CONVERSATION_ID, conversationId)
                .set(m.UPDATED_AT, currentLocalDateTime())
                .returning(m.MEMORY_ID)
                .fetchOne(m.MEMORY_ID);
    }

    /**
     * 新增事实，按 (user_id, content_hash) 去重：已经有同一条时只刷新更新时间，不占上限；
     * 来源取更强的一个（用户明说过的事实，之后被推断出来也还算用户明说）。
     */
    public long upsertFact(int userId, String content, String contentHash, String source, String conversationId) {
        var m = USER_MEMORY;
        return dsl.insertInto(m, m.USER_ID, m.KIND, m.CONTENT, m.SOURCE, m.CONTENT_HASH, m.SOURCE_CONVERSATION_ID)
                .values(userId, "fact", content, source, contentHash, conversationId)
                .onConflict(m.USER_ID, m.CONTENT_HASH).where(m.KIND.eq(inline("fact")))
                .doUpdate()
                .set(m.SOURCE, when(m.SOURCE.eq(inline("user_explicit")), m.SOURCE).otherwise(source))
                .set(m.UPDATED_AT, currentLocalDateTime())
                .returning(m.MEMORY_ID)
                .fetchOne(m.MEMORY_ID);
    }

    /** 本人另一条内容相同的事实（改写已有事实时用来合并）。 */
    public Optional<Long> findFactByHash(int userId, String contentHash, long excludeId) {
        var m = USER_MEMORY;
        return dsl.select(m.MEMORY_ID).from(m)
                .where(m.USER_ID.eq(userId).and(m.KIND.eq("fact")).and(m.CONTENT_HASH.eq(contentHash))
                        .and(m.MEMORY_ID.ne(excludeId)))
                .fetchOptional(m.MEMORY_ID);
    }

    /** 改写本人的一条事实；不存在、不是本人的或不是事实时返回 false。 */
    public boolean updateFact(int userId, long memoryId, String content, String contentHash, String source,
                              String conversationId) {
        var m = USER_MEMORY;
        return dsl.update(m)
                .set(m.CONTENT, content)
                .set(m.CONTENT_HASH, contentHash)
                .set(m.SOURCE, source)
                .set(m.SOURCE_CONVERSATION_ID, conversationId)
                .set(m.UPDATED_AT, currentLocalDateTime())
                .where(m.USER_ID.eq(userId).and(m.MEMORY_ID.eq(memoryId)).and(m.KIND.eq("fact")))
                .execute() > 0;
    }

    public void touch(int userId, long memoryId) {
        dsl.update(USER_MEMORY).set(USER_MEMORY.UPDATED_AT, currentLocalDateTime())
                .where(USER_MEMORY.USER_ID.eq(userId).and(USER_MEMORY.MEMORY_ID.eq(memoryId)))
                .execute();
    }

    public boolean isFact(int userId, long memoryId) {
        return dsl.fetchExists(USER_MEMORY, USER_MEMORY.USER_ID.eq(userId)
                .and(USER_MEMORY.MEMORY_ID.eq(memoryId)).and(USER_MEMORY.KIND.eq("fact")));
    }

    /** 事实超过 max 条时，删掉最早更新的那些（更新时间相同时先删 ID 小的），返回删掉的 ID。 */
    public List<Long> evictFactsBeyond(int userId, int max) {
        var m = USER_MEMORY;
        var keep = dsl.select(m.MEMORY_ID).from(m)
                .where(m.USER_ID.eq(userId).and(m.KIND.eq("fact")))
                .orderBy(m.UPDATED_AT.desc(), m.MEMORY_ID.desc())
                .offset(max);
        return dsl.deleteFrom(m)
                .where(m.USER_ID.eq(userId).and(m.MEMORY_ID.in(keep)))
                .returning(m.MEMORY_ID)
                .fetch(m.MEMORY_ID)
                .stream().sorted().toList();
    }

    // ---- 设置 ----

    /** 没有行时按默认值（开启、未告知）。 */
    public MemorySettings settings(int userId) {
        var s = USER_MEMORY_SETTINGS;
        return dsl.select(s.ENABLED, s.NOTICE_ACKNOWLEDGED_AT).from(s).where(s.USER_ID.eq(userId))
                .fetchOptional(r -> new MemorySettings(r.value1(), r.value2()))
                .orElse(new MemorySettings(true, null));
    }

    /** 锁住本人的设置行：同一个人的记忆写入串行执行，上限淘汰才不会被并发写入绕过。没有行时返回 null。 */
    public MemorySettings lockSettings(int userId) {
        var s = USER_MEMORY_SETTINGS;
        return dsl.select(s.ENABLED, s.NOTICE_ACKNOWLEDGED_AT).from(s).where(s.USER_ID.eq(userId)).forUpdate()
                .fetchOptional(r -> new MemorySettings(r.value1(), r.value2()))
                .orElse(null);
    }

    public void setEnabled(int userId, boolean enabled) {
        var s = USER_MEMORY_SETTINGS;
        dsl.insertInto(s, s.USER_ID, s.ENABLED).values(userId, enabled)
                .onConflict(s.USER_ID).doUpdate()
                .set(s.ENABLED, enabled)
                .set(s.UPDATED_AT, currentLocalDateTime())
                .execute();
    }

    /** 记录第一次看过记忆说明的时间；已经记过的保持不变。 */
    public void acknowledgeNotice(int userId) {
        var s = USER_MEMORY_SETTINGS;
        dsl.insertInto(s, s.USER_ID, s.NOTICE_ACKNOWLEDGED_AT).values(val(userId), currentLocalDateTime())
                .onConflict(s.USER_ID).doUpdate()
                .set(s.NOTICE_ACKNOWLEDGED_AT, when(s.NOTICE_ACKNOWLEDGED_AT.isNull(), currentLocalDateTime())
                        .otherwise(s.NOTICE_ACKNOWLEDGED_AT))
                .set(s.UPDATED_AT, currentLocalDateTime())
                .execute();
    }

    // ---- 幂等键 ----

    public record StoredWrite(String requestHash, String response) {
    }

    /** 删掉本人超过保留期的幂等键。过期按数据库时钟算，和 created_at 的 now() 是同一个时钟，不受 JVM 时钟影响。 */
    public void purgeExpiredKeys(int userId, Duration retention) {
        dsl.deleteFrom(MEMORY_WRITE_KEY)
                .where(MEMORY_WRITE_KEY.USER_ID.eq(userId)
                        .and(condition("{0} < now() - make_interval(secs => {1})",
                                MEMORY_WRITE_KEY.CREATED_AT, inline(retention.toSeconds()))))
                .execute();
    }

    /**
     * 占用一个幂等键：插入成功返回 true。同一个键正被另一个事务处理时，这里会等它提交或回滚；
     * 它提交了就返回 false（调用方读出第一次的响应），它回滚了就由这次插入成功。
     */
    public boolean claimKey(int userId, String key, String requestHash) {
        var k = MEMORY_WRITE_KEY;
        return dsl.insertInto(k, k.USER_ID, k.IDEMPOTENCY_KEY, k.REQUEST_HASH).values(userId, key, requestHash)
                .onConflictDoNothing()
                .execute() > 0;
    }

    public Optional<StoredWrite> findKey(int userId, String key) {
        var k = MEMORY_WRITE_KEY;
        return dsl.select(k.REQUEST_HASH, k.RESPONSE).from(k)
                .where(k.USER_ID.eq(userId).and(k.IDEMPOTENCY_KEY.eq(key)))
                .fetchOptional(r -> new StoredWrite(r.value1(), r.value2()));
    }

    public void saveResponse(int userId, String key, String response) {
        var k = MEMORY_WRITE_KEY;
        dsl.update(k).set(k.RESPONSE, response)
                .where(k.USER_ID.eq(userId).and(k.IDEMPOTENCY_KEY.eq(key)))
                .execute();
    }
}
