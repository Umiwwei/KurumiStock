package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.jooq.tables.records.UserNotificationRecord;
import org.jooq.DSLContext;
import org.jooq.Field;
import org.jooq.impl.DSL;
import org.springframework.stereotype.Repository;

import java.time.OffsetDateTime;
import java.util.List;

import static com.xinwei.kurumistock.jooq.Tables.CONSUMED_EVENT;
import static com.xinwei.kurumistock.jooq.Tables.USER_NOTIFICATION;
import static org.jooq.impl.DSL.field;

/**
 * 通知相关的两张表（V10 consumed_event、V11 user_notification，ADR 0021）的 jOOQ 仓储。
 * <p>
 * 幂等由数据库唯一键保证：同一个消费组对同一个 event_id 只有一行 consumed_event；
 * 同一个用户对同一个 event_id 只有一条通知。
 */
@Repository
public class NotificationRepository {

    private static final Field<OffsetDateTime> NOW = field("clock_timestamp()", OffsetDateTime.class);

    private final DSLContext dsl;

    public NotificationRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    /**
     * 消费幂等记录：同一个消费组 + eventId 已存在时 DO NOTHING，返回 0。
     *
     * @return 1 表示第一次消费，0 表示重复投递
     */
    public int insertConsumed(String consumerGroup, String eventId) {
        var c = CONSUMED_EVENT;
        return dsl.insertInto(c)
                .set(c.CONSUMER_GROUP, consumerGroup)
                .set(c.EVENT_ID, eventId)
                .onConflict(c.CONSUMER_GROUP, c.EVENT_ID).doNothing()
                .execute();
    }

    /**
     * 写一条通知；唯一键 (user_id, event_id) 冲突时 DO NOTHING，不覆盖已有行
     * （所以重复投递既不会多一行、也不会重复推送给前端，ADR 0023）。
     *
     * @return 真正插进去的那一行（带数据库生成的 notification_id、create_time）；
     *         这个用户已经有同一事件的通知时返回 null
     */
    public UserNotificationRecord insertIfAbsent(
            int userId, String type, String title, String content, String eventId) {
        var n = USER_NOTIFICATION;
        return dsl.insertInto(n)
                .set(n.USER_ID, userId)
                .set(n.TYPE, type)
                .set(n.TITLE, title)
                .set(n.CONTENT, content)
                .set(n.EVENT_ID, eventId)
                .onConflict(n.USER_ID, n.EVENT_ID).doNothing()
                .returning()
                .fetchOne();
    }

    /**
     * 本人最新的 limit 条通知，按 notification_id 倒序（游标分页用 ID，排序稳定）。
     *
     * @param before     只取 notification_id 小于它的行，null 表示第一页
     * @param unreadOnly 只看未读
     */
    public List<UserNotificationRecord> findByUser(int userId, int limit, Long before, boolean unreadOnly) {
        var n = USER_NOTIFICATION;
        var condition = n.USER_ID.eq(userId);
        if (before != null) {
            condition = condition.and(n.NOTIFICATION_ID.lt(before));
        }
        if (unreadOnly) {
            condition = condition.and(n.IS_READ.isFalse());
        }
        return dsl.selectFrom(n)
                .where(condition)
                .orderBy(n.NOTIFICATION_ID.desc())
                .limit(limit)
                .fetch();
    }

    /** 把本人所有未读通知标记为已读；已经读过的行不改 read_time。返回本次标记条数。 */
    public int markAllRead(int userId) {
        var n = USER_NOTIFICATION;
        return dsl.update(n)
                .set(n.IS_READ, true)
                .set(n.READ_TIME, DSL.coalesce(n.READ_TIME, NOW))
                .where(n.USER_ID.eq(userId).and(n.IS_READ.isFalse()))
                .execute();
    }

    public long unreadCount(int userId) {
        var n = USER_NOTIFICATION;
        return dsl.fetchCount(n, n.USER_ID.eq(userId).and(n.IS_READ.isFalse()));
    }

    /**
     * 标记本人通知已读。已经读过的也返回 1（不改 read_time）；不是本人的返回 0。
     *
     * @return 受影响行数：0 表示不存在或不属于这个用户
     */
    public int markRead(long notificationId, int userId) {
        var n = USER_NOTIFICATION;
        return dsl.update(n)
                .set(n.IS_READ, true)
                .set(n.READ_TIME, DSL.coalesce(n.READ_TIME, NOW))
                .where(n.NOTIFICATION_ID.eq(notificationId).and(n.USER_ID.eq(userId)))
                .execute();
    }
}
