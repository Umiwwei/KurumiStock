package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 站内通知接口（ADR 0021）：未登录 401，只能看到/标记自己的通知，别人的通知返回 404。
 */
class NotificationApiIT extends IntegrationTest {

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired NotificationRepository notifications;
    @Autowired JdbcTemplate jdbc;

    MockMvc mvc;
    int userId;
    String token;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        userId = data.newUser().getUserId();
        token = tokenService.issue(userId, "trader", false);
    }

    @Test
    void requestsWithoutTokenAreRejected() throws Exception {
        mvc.perform(get("/api/notifications")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/notifications/unread-count")).andExpect(status().isUnauthorized());
        mvc.perform(put("/api/notifications/1/read")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/notifications/read-all")).andExpect(status().isUnauthorized());
    }

    @Test
    void listsOnlyOwnNotifications() throws Exception {
        int other = data.newUser().getUserId();
        notifications.insertIfAbsent(userId, "ORDER_FILLED", "成交提醒", "成交提醒：买入 000001 10 股 @ 12.340",
                "order:1:filled");
        notifications.insertIfAbsent(userId, "ORDER_CANCELLED", "撤单提醒", "撤单提醒：卖出 000002 5 股（限价 9.500）已撤销",
                "order:2:cancelled");
        notifications.insertIfAbsent(other, "ORDER_FILLED", "别人的提醒", "不应该看到", "order:3:filled");

        mvc.perform(get("/api/notifications").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2))
                .andExpect(jsonPath("$[0].title").value("撤单提醒"))
                .andExpect(jsonPath("$[0].isRead").value(false))
                .andExpect(jsonPath("$[0].createTime").isString());

        mvc.perform(get("/api/notifications?limit=1").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(1));
    }

    @Test
    void unreadCountAndMarkRead() throws Exception {
        notifications.insertIfAbsent(userId, "ORDER_FILLED", "成交提醒", "第一条", "order:10:filled");
        notifications.insertIfAbsent(userId, "ORDER_FILLED", "成交提醒", "第二条", "order:11:filled");
        long first = notificationId("order:10:filled");

        mvc.perform(get("/api/notifications/unread-count").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.count").value(2));

        mvc.perform(put("/api/notifications/" + first + "/read").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk());
        // 重复标记也成功，不把已读改回未读
        mvc.perform(put("/api/notifications/" + first + "/read").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk());

        mvc.perform(get("/api/notifications/unread-count").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.count").value(1));
        org.assertj.core.api.Assertions.assertThat(jdbc.queryForObject(
                "SELECT is_read FROM user_notification WHERE notification_id = ?", Boolean.class, first)).isTrue();
        org.assertj.core.api.Assertions.assertThat(jdbc.queryForObject(
                "SELECT read_time FROM user_notification WHERE notification_id = ?", java.time.OffsetDateTime.class,
                first)).isNotNull();
    }

    @Test
    void cannotReadOrMarkOthersNotification() throws Exception {
        int other = data.newUser().getUserId();
        notifications.insertIfAbsent(other, "ORDER_FILLED", "成交提醒", "别人的通知", "order:20:filled");
        long othersNotificationId = notificationId("order:20:filled");

        mvc.perform(put("/api/notifications/" + othersNotificationId + "/read")
                        .header("Authorization", "Bearer " + token))
                .andExpect(status().isNotFound());
        mvc.perform(put("/api/notifications/999999/read").header("Authorization", "Bearer " + token))
                .andExpect(status().isNotFound());
        // 别人的通知还是未读
        org.assertj.core.api.Assertions.assertThat(jdbc.queryForObject(
                "SELECT is_read FROM user_notification WHERE notification_id = ?", Boolean.class,
                othersNotificationId)).isFalse();
    }

    @Test
    void pagesWithBeforeCursorAndUnreadFilter() throws Exception {
        notifications.insertIfAbsent(userId, "ORDER_FILLED", "成交提醒", "一", "order:30:filled");
        notifications.insertIfAbsent(userId, "ORDER_FILLED", "成交提醒", "二", "order:31:filled");
        notifications.insertIfAbsent(userId, "ORDER_CANCELLED", "撤单提醒", "三", "order:32:cancelled");

        // 第一页：最新两条（ID 倒序）
        String firstPage = mvc.perform(get("/api/notifications?limit=2")
                        .header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2))
                .andExpect(jsonPath("$[0].content").value("三"))
                .andExpect(jsonPath("$[1].content").value("二"))
                .andReturn().getResponse().getContentAsString();
        long cursor = notificationId("order:31:filled");

        // 第二页：before 游标之后只剩一条，且不含游标本身
        mvc.perform(get("/api/notifications?limit=2&before=" + cursor)
                        .header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(1))
                .andExpect(jsonPath("$[0].content").value("一"));

        // 未读筛选：把「三」标记已读后，unread=true 只返回两条
        long third = notificationId("order:32:cancelled");
        mvc.perform(put("/api/notifications/" + third + "/read").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk());
        mvc.perform(get("/api/notifications?unread=true").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2))
                .andExpect(jsonPath("$[?(@.isRead == true)]").isEmpty());
        org.assertj.core.api.Assertions.assertThat(firstPage).contains("\"content\":\"三\"");
    }

    @Test
    void markAllReadOnlyTouchesOwnUnread() throws Exception {
        int other = data.newUser().getUserId();
        notifications.insertIfAbsent(userId, "ORDER_FILLED", "成交提醒", "一", "order:40:filled");
        notifications.insertIfAbsent(userId, "ORDER_FILLED", "成交提醒", "二", "order:41:filled");
        notifications.insertIfAbsent(other, "ORDER_FILLED", "别人的提醒", "别人的", "order:42:filled");

        mvc.perform(post("/api/notifications/read-all").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.count").value(2));
        mvc.perform(get("/api/notifications/unread-count").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.count").value(0));
        // 别人的仍未读
        org.assertj.core.api.Assertions.assertThat(jdbc.queryForObject(
                "SELECT is_read FROM user_notification WHERE event_id = ?", Boolean.class, "order:42:filled")).isFalse();
        // 再调一次没有可标记的
        mvc.perform(post("/api/notifications/read-all").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.count").value(0));
    }

    private long notificationId(String eventId) {
        return jdbc.queryForObject("SELECT notification_id FROM user_notification WHERE event_id = ?",
                Long.class, eventId);
    }
}
