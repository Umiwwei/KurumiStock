package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.not;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P4 T1：生成待确认记录。alice 是当前用户，bob 是另一个用户。
 * 这组接口只写待确认表和审计表，每条用例都不应该改动任何业务表（{@link #assertBusinessTablesUnchanged}）。
 */
@TestPropertySource(properties = "app.agent.writes.enabled=true")
class PendingActionIT extends IntegrationTest {

    private static final String STOCK = "910001";
    private static final String UNPRICED = "910002";
    private static final String PREFIX = AgentApi.PREFIX + "/pending-actions";

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Value("${app.agent.service-token}") String serviceToken;

    MockMvc mvc;
    int alice;
    int bob;
    String aliceToken;
    String bobToken;
    int keySeq;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        alice = data.newUser().getUserId();
        bob = data.newUser().getUserId();
        aliceToken = data.delegate(tokenService.issue(alice, "alice", false));
        bobToken = data.delegate(tokenService.issue(bob, "bob", false));
        data.stockInfo(STOCK, "测试股票", "SSE");
        data.stockInfo(UNPRICED, "没有行情", "SSE");
        data.quote(STOCK, "10.00");
        data.asset(alice, "10000.00");
    }

    // ---- 请求工具 ----

    private ResultActions create(String token, String path, String key, String body) throws Exception {
        var request = post(PREFIX + path)
                .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON).content(body);
        if (key != null) {
            request.header("Idempotency-Key", key);
        }
        return mvc.perform(request);
    }

    private ResultActions order(String body) throws Exception {
        return create(aliceToken, "/orders", "key-" + keySeq++, body);
    }

    private static String market(String side, String quantity) {
        return "{\"stockNumber\":\"%s\",\"side\":\"%s\",\"quantity\":%s}".formatted(STOCK, side, quantity);
    }

    private static String limit(String stock, String side, String quantity, String price) {
        return "{\"stockNumber\":\"%s\",\"side\":\"%s\",\"quantity\":%s,\"limitPrice\":%s}".formatted(stock, side, quantity, price);
    }

    private static String stock(String stockNumber) {
        return "{\"stockNumber\":\"%s\"}".formatted(stockNumber);
    }

    private int rows(int userId) {
        return jdbc.queryForObject("SELECT count(*) FROM agent_pending_action WHERE user_id = ?", Integer.class, userId);
    }

    private Map<String, Object> row(int userId) {
        return jdbc.queryForMap("SELECT * FROM agent_pending_action WHERE user_id = ?", userId);
    }

    private double ttlSeconds(int userId) {
        return jdbc.queryForObject(
                "SELECT extract(epoch FROM expires_at - clock_timestamp())::float8 FROM agent_pending_action WHERE user_id = ?",
                Double.class, userId);
    }

    private int openOrder(int userId) {
        return jdbc.queryForObject("INSERT INTO pending_orders (user_id, stock_number, side, quantity, limit_price, status, create_time) "
                + "VALUES (?, ?, 'buy', 10, 9, 'pending', now()) RETURNING pending_order_id", Integer.class, userId, STOCK);
    }

    private void assertBusinessTablesUnchanged() {
        for (String table : List.of("trade_orders", "trade_records", "user_positions", "user_pick_stock")) {
            assertThat(jdbc.queryForObject("SELECT count(*) FROM " + table + " WHERE user_id = ?", Integer.class, alice))
                    .as(table).isZero();
        }
        assertThat(jdbc.queryForObject("SELECT account_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, alice))
                .isEqualByComparingTo("10000.00");
    }

    // ---- 生成 ----

    @Test
    void marketOrderOnlyCreatesPendingRecordWithServerPrice() throws Exception {
        order(market("buy", "100"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.actionType").value("place_order"))
                .andExpect(jsonPath("$.status").value("pending"))
                .andExpect(jsonPath("$.id").isNotEmpty())
                .andExpect(jsonPath("$.expiresAt").isNotEmpty());

        Map<String, Object> row = row(alice);
        assertThat(row.get("status")).isEqualTo("pending");
        assertThat((BigDecimal) row.get("reference_price")).as("价格来自服务端").isEqualByComparingTo("10.000");
        assertThat(row.get("args").toString()).contains("\"side\": \"buy\"", "\"quantity\": \"100\"");
        assertThat((String) row.get("args_hash")).hasSize(64);
        assertThat(ttlSeconds(alice)).as("交易类 60 秒").isBetween(50.0, 60.0);
        assertBusinessTablesUnchanged();
    }

    @Test
    void requestCannotSupplyPriceOrIdentity() throws Exception {
        // 多传的字段被忽略：参考价仍是服务端的，记录仍是 alice 的。模型多传字段由 Agent 侧的参数模型拒绝
        order("{\"stockNumber\":\"%s\",\"side\":\"buy\",\"quantity\":1,\"referencePrice\":0.01,\"userId\":%d}".formatted(STOCK, bob))
                .andExpect(status().isOk());
        assertThat((BigDecimal) row(alice).get("reference_price")).isEqualByComparingTo("10.000");
        assertThat(rows(bob)).isZero();
    }

    @Test
    void limitOrderNeedsNoQuoteAndKeepsNoReferencePrice() throws Exception {
        order(limit(UNPRICED, "buy", "10", "20.5")).andExpect(status().isOk());
        Map<String, Object> row = row(alice);
        assertThat(row.get("reference_price")).isNull();
        assertThat(row.get("args").toString()).contains("\"limitPrice\": \"20.5\"");
        assertThat(ttlSeconds(alice)).isBetween(50.0, 60.0);
        assertBusinessTablesUnchanged();
    }

    @Test
    void marketOrderWithoutQuoteIsRejected() throws Exception {
        order("{\"stockNumber\":\"%s\",\"side\":\"buy\",\"quantity\":1}".formatted(UNPRICED))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("quote_not_found"));
        assertThat(rows(alice)).isZero();
    }

    @Test
    void unknownStockIsRejectedForMarketLimitAndWatchlist() throws Exception {
        order("{\"stockNumber\":\"999999\",\"side\":\"buy\",\"quantity\":1}")
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("stock_not_found"));
        order(limit("999999", "buy", "1", "1"))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("stock_not_found"));
        create(aliceToken, "/watchlist-additions", "w1", stock("999999"))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("stock_not_found"));
        assertThat(rows(alice)).isZero();
    }

    // ---- 资金和持仓（D6）----

    @Test
    void buyBeyondCashIsRejectedForMarketAndLimit() throws Exception {
        order(market("buy", "1000")).andExpect(status().isOk());  // 恰好等于可用资金
        order(market("buy", "1000.01"))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.code").value("insufficient_balance"));
        order(limit(STOCK, "buy", "101", "100"))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.code").value("insufficient_balance"));
        assertThat(rows(alice)).isOne();
    }

    @Test
    void sellBeyondPositionIsRejectedForMarketAndLimit() throws Exception {
        order(market("sell", "1")).andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.code").value("insufficient_position"));
        data.position(alice, STOCK, "100", "8.00");
        order(limit(STOCK, "sell", "100.01", "1")).andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.code").value("insufficient_position"));
        order(market("sell", "100")).andExpect(status().isOk());
        assertThat(rows(alice)).isOne();
    }

    @Test
    void noAccountIsRejected() throws Exception {
        create(bobToken, "/orders", "k", market("buy", "1"))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("account_not_found"));
        assertThat(rows(bob)).isZero();
    }

    // ---- 请求体校验 ----

    @Test
    void invalidArgumentsAreRejectedWithoutEchoingValues() throws Exception {
        for (String body : List.of(
                market("buy", "0"),
                market("buy", "-1"),
                market("buy", "1.001"),
                market("hold", "1"),
                limit(STOCK, "buy", "1", "0"),
                limit(STOCK, "buy", "1", "1.0001"),
                "{\"stockNumber\":\"ABC\",\"side\":\"buy\",\"quantity\":1}",
                "{\"side\":\"buy\",\"quantity\":1}",
                "{\"stockNumber\":\"%s\",\"side\":\"buy\"}".formatted(STOCK),
                "not json")) {
            order(body)
                    .andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.code").value("invalid_argument"))
                    .andExpect(content().string(not(containsString("hold"))));
        }
        assertThat(rows(alice)).isZero();
    }

    @Test
    void idempotencyKeyIsRequiredAndValidated() throws Exception {
        create(aliceToken, "/orders", null, market("buy", "1"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("invalid_argument"));
        create(aliceToken, "/orders", "bad key!", market("buy", "1"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("invalid_argument"));
        assertThat(rows(alice)).isZero();
    }

    @Test
    void originHeadersAreStoredAndValidated() throws Exception {
        var request = post(PREFIX + "/orders")
                .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken).header("Authorization", "Bearer " + aliceToken)
                .header("Idempotency-Key", "k").header(AgentApi.CONVERSATION_HEADER, "conv-1")
                .header(AgentApi.PROMPT_HEADER, "system_write@1")
                .contentType(MediaType.APPLICATION_JSON).content(market("buy", "1"));
        mvc.perform(request).andExpect(status().isOk());
        Map<String, Object> row = row(alice);
        assertThat(row.get("conversation_id")).isEqualTo("conv-1");
        assertThat(row.get("prompt_ref")).isEqualTo("system_write@1");
        assertThat(jdbc.queryForObject("SELECT prompt_ref FROM agent_audit_log WHERE user_id = ?", String.class, alice))
                .isEqualTo("system_write@1");

        mvc.perform(post(PREFIX + "/orders")
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken).header("Authorization", "Bearer " + aliceToken)
                        .header("Idempotency-Key", "k2").header(AgentApi.PROMPT_HEADER, "bad ref!")
                        .contentType(MediaType.APPLICATION_JSON).content(market("buy", "1")))
                .andExpect(status().isBadRequest());
    }

    // ---- 幂等（ADR 0003）----

    @Test
    void replayReturnsTheSameRecord() throws Exception {
        String first = create(aliceToken, "/orders", "k", market("buy", "100")).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        // 100 和 100.00 是同一个参数
        String again = create(aliceToken, "/orders", "k", market("buy", "100.00")).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        assertThat(again).isEqualTo(first);
        assertThat(rows(alice)).isOne();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM agent_audit_log WHERE user_id = ?", Integer.class, alice)).isOne();
    }

    @Test
    void sameKeyWithDifferentArgsIsRejected() throws Exception {
        create(aliceToken, "/orders", "k", market("buy", "100")).andExpect(status().isOk());
        create(aliceToken, "/orders", "k", market("buy", "101"))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("idempotency_key_reused"));
        // 同样的键配另一种操作
        create(aliceToken, "/watchlist-additions", "k", stock(STOCK))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("idempotency_key_reused"));
        assertThat(rows(alice)).isOne();
    }

    @Test
    void keysAreScopedPerUser() throws Exception {
        data.asset(bob, "10000.00");
        create(aliceToken, "/orders", "k", market("buy", "1")).andExpect(status().isOk());
        create(bobToken, "/orders", "k", market("buy", "2")).andExpect(status().isOk());
        assertThat(rows(alice)).isOne();
        assertThat(rows(bob)).isOne();
    }

    @Test
    void rejectedRequestDoesNotConsumeTheKey() throws Exception {
        create(aliceToken, "/orders", "k", market("sell", "1")).andExpect(status().isUnprocessableContent());
        create(aliceToken, "/orders", "k", market("buy", "1")).andExpect(status().isOk());
        assertThat(rows(alice)).isOne();
    }

    // ---- 有效条数上限（D9）----

    @Test
    void activeRecordsAreCapped() throws Exception {
        for (int i = 0; i < PendingActionService.MAX_ACTIVE; i++) {
            create(aliceToken, "/orders", "k" + i, market("buy", "1")).andExpect(status().isOk());
        }
        create(aliceToken, "/orders", "over", market("buy", "1"))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("too_many_pending_actions"));
        assertThat(rows(alice)).isEqualTo(PendingActionService.MAX_ACTIVE);
        // 重放已有的不算新增
        create(aliceToken, "/orders", "k0", market("buy", "1")).andExpect(status().isOk());

        // 已过期的不占名额，即使定时任务还没改状态
        jdbc.update("UPDATE agent_pending_action SET expires_at = now() - interval '1 second' WHERE user_id = ? AND idempotency_key = 'k0'", alice);
        create(aliceToken, "/orders", "over", market("buy", "1")).andExpect(status().isOk());
    }

    // ---- 撤单 ----

    @Test
    void cancelOnlyAcceptsOwnOpenOrders() throws Exception {
        int mine = openOrder(alice);
        create(aliceToken, "/order-cancellations", "c1", "{\"pendingOrderId\":%d}".formatted(mine))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.actionType").value("cancel_order"));
        assertThat(ttlSeconds(alice)).as("撤单算交易类").isBetween(50.0, 60.0);
        assertThat(jdbc.queryForObject("SELECT status FROM pending_orders WHERE pending_order_id = ?", String.class, mine))
                .as("只生成记录，挂单没有动").isEqualTo("pending");

        int bobs = openOrder(bob);
        create(aliceToken, "/order-cancellations", "c2", "{\"pendingOrderId\":%d}".formatted(bobs))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("order_not_found"));
        // 管理员也只能撤自己的
        String admin = data.delegate(tokenService.issue(data.newUser().getUserId(), "admin", true));
        create(admin, "/order-cancellations", "c3", "{\"pendingOrderId\":%d}".formatted(bobs))
                .andExpect(status().isNotFound());

        jdbc.update("UPDATE pending_orders SET status = 'executed' WHERE pending_order_id = ?", mine);
        create(aliceToken, "/order-cancellations", "c4", "{\"pendingOrderId\":%d}".formatted(mine))
                .andExpect(status().isNotFound());
        create(aliceToken, "/order-cancellations", "c5", "{\"pendingOrderId\":2147483000}")
                .andExpect(status().isNotFound());
        assertThat(rows(alice)).isOne();
        assertThat(rows(bob)).isZero();
    }

    // ---- 自选 ----

    @Test
    void watchlistActionsCheckCurrentState() throws Exception {
        create(aliceToken, "/watchlist-removals", "w1", stock(STOCK))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("not_in_watchlist"));
        create(aliceToken, "/watchlist-additions", "w2", stock(STOCK))
                .andExpect(status().isOk()).andExpect(jsonPath("$.actionType").value("add_to_watchlist"));
        assertThat(ttlSeconds(alice)).as("自选 10 分钟").isBetween(590.0, 600.0);
        assertBusinessTablesUnchanged();
        jdbc.update("DELETE FROM agent_pending_action WHERE user_id = ?", alice);

        jdbc.update("INSERT INTO user_pick_stock (stock_number, user_id) VALUES (?, ?)", STOCK, alice);
        create(aliceToken, "/watchlist-additions", "w3", stock(STOCK))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("already_in_watchlist"));
        create(aliceToken, "/watchlist-removals", "w4", stock(STOCK))
                .andExpect(status().isOk()).andExpect(jsonPath("$.actionType").value("remove_from_watchlist"));
        // bob 的自选不影响 alice 的判断
        assertThat(rows(bob)).isZero();
    }

    // ---- 审计（D13）和删除 ----

    @Test
    void creationIsAuditedWithStructuredFieldsAndSurvivesAccountDeletion() throws Exception {
        order(market("buy", "1")).andExpect(status().isOk());
        Map<String, Object> audit = jdbc.queryForMap("SELECT * FROM agent_audit_log WHERE user_id = ?", alice);
        assertThat(audit.get("event")).isEqualTo("created");
        assertThat(audit.get("action_type")).isEqualTo("place_order");
        assertThat(audit.get("args_hash")).isEqualTo(row(alice).get("args_hash"));

        jdbc.update("DELETE FROM user_assets WHERE user_id = ?", alice);
        jdbc.update("DELETE FROM users WHERE user_id = ?", alice);
        assertThat(rows(alice)).as("待确认记录级联删除").isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM agent_audit_log WHERE user_id = ?", Integer.class, alice))
                .as("审计保留").isOne();
    }

    // ---- get_open_orders ----

    @Test
    void openOrdersOnlyListsOwnPendingOrders() throws Exception {
        int mine = openOrder(alice);
        int filled = openOrder(alice);
        jdbc.update("UPDATE pending_orders SET status = 'executed' WHERE pending_order_id = ?", filled);
        openOrder(bob);

        mvc.perform(get(AgentApi.PREFIX + "/orders/open")
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken).header("Authorization", "Bearer " + aliceToken))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items", hasSize(1)))
                .andExpect(jsonPath("$.items[*].pendingOrderId", contains(mine)))
                .andExpect(jsonPath("$.items[0].stockName").value("测试股票"))
                .andExpect(jsonPath("$.items[0].side").value("buy"));
        mvc.perform(get(AgentApi.PREFIX + "/orders/open?limit=0")
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken).header("Authorization", "Bearer " + aliceToken))
                .andExpect(status().isBadRequest());
    }

    // ---- 鉴权 ----

    @Test
    void creationRequiresServiceTokenAndUserJwt() throws Exception {
        mvc.perform(post(PREFIX + "/orders").header("Authorization", "Bearer " + aliceToken)
                        .header("Idempotency-Key", "k").contentType(MediaType.APPLICATION_JSON).content(market("buy", "1")))
                .andExpect(status().isUnauthorized()).andExpect(jsonPath("$.code").value("service_unauthorized"));
        mvc.perform(post(PREFIX + "/orders").header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .header("Idempotency-Key", "k").contentType(MediaType.APPLICATION_JSON).content(market("buy", "1")))
                .andExpect(status().isUnauthorized()).andExpect(jsonPath("$.code").value("unauthenticated"));
        // 查询串里带别人的 userId：OwnershipInterceptor 拦下
        mvc.perform(post(PREFIX + "/orders?userId=" + bob)
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken).header("Authorization", "Bearer " + aliceToken)
                        .header("Idempotency-Key", "k").contentType(MediaType.APPLICATION_JSON).content(market("buy", "1")))
                .andExpect(status().isForbidden());
        assertThat(rows(alice)).isZero();
    }
}
