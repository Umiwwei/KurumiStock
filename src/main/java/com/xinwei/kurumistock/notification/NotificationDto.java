package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.jooq.tables.records.UserNotificationRecord;

import java.time.OffsetDateTime;

/** 通知接口的返回体（GET /api/notifications）。 */
public record NotificationDto(long notificationId,
                              String type,
                              String title,
                              String content,
                              boolean isRead,
                              OffsetDateTime createTime) {

    static NotificationDto of(UserNotificationRecord record) {
        return new NotificationDto(record.getNotificationId(), record.getType(), record.getTitle(),
                record.getContent(), record.getIsRead(), record.getCreateTime());
    }
}
