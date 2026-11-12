package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.CancelOrderRequest;
import com.xinwei.kurumistock.agent.AgentModels.PlaceOrderRequest;
import com.xinwei.kurumistock.agent.AgentModels.WatchlistActionRequest;
import com.xinwei.kurumistock.agent.PendingActionService.Origin;
import com.xinwei.kurumistock.jooq.tables.records.AgentPendingActionRecord;
import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.service.QuoteService;
import com.xinwei.kurumistock.service.TradeRecordService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.context.WebApplicationContext;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.reset;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P4 T2：确认与执行。确认要在自己的事务里提交或回滚，所以不用基类的回滚事务，结束时自己清理。
 * alice 是当前用户，bob 是另一个用户。
 */
@TestPropertySource(properties = "app.agent.writes.enabled=true")
@Transactional(propagation = Propagation.NOT_SUPPORTED)
class PendingActionConfirmIT extends IntegrationTest {

    private static final String STOCK = "910011";

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Autowired PendingActionService creator;
    @Autowired PendingActionConfirmService confirmer;
    @Autowired PendingActionRepository repo;
    @Autowired PendingActionSweeper sweeper;
    @MockitoSpyBean QuoteService quotes;
    @MockitoSpyBean TradeRecordService tradeRecords;
    @MockitoSpyBean MarketRepository market;
    @Value("${app.agent.service-token}") String serviceToken;

    MockMvc mvc;
    int alice;
    int bob;
    int admin;
    String aliceToken;
    String bobToken;
    String adminToken;
    int keySeq;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        alice = data.newUser().getUserId();
        bob = data.newUser().getUserId();
        admin = data.newUser().getUserId();
        aliceToken = tokenService.issue(alice, "alice", false);
        bobToken = tokenService.issue(bob, "bob", false);
        adminToken = tokenService.issue(admin, "admin", true);
        data.stockInfo(STOCK, "确认测试", "SSE");
        data.quote(STOCK, "10.00");
        data.asset(alice, "10000.00");
    }

    @AfterEach
    void cleanUp() {
        reset(quotes, tradeRecords, market);
        for (int user : List.of(alice, bob, admin)) {
            for (String table : List.of("agent_audit_log", "agent_pending_action", "trade_records", "trade_orders",
                    "pending_orders", "user_pick_stock", "user_positions", "user_assets", "users")) {
                jdbc.update("DELETE FROM " + table + " WHERE user_id = ?", user);
            }
        }
        jdbc.update("DELETE FROM latest_quote WHERE symbol = ?", STOCK);
        jdbc.update("DELETE FROM stock_info WHERE stock_number = ?", STOCK);
    }

    // ---- 工具 ----

    private Origin origin() {
        return new Origin("key-" + keySeq++, "conv", "system_write@1");
    }

    private UUID market(String side, String quantity) {
        return UUID.fromString(creator.placeOrder(alice, origin(),
                new PlaceOrderRequest(STOCK, side, new BigDecimal(quantity), null)).id());
    }

    private UUID limit(String side, String quantity, String price) {
        return UUID.fromString(creator.placeOrder(alice, origin(),
                new PlaceOrderRequest(STOCK, side, new BigDecimal(quantity), new BigDecimal(price))).id());
    }

    private AgentPendingActionRecord record(UUID id) {
        return repo.find(alice, id).orElseThrow();
    }

    private String hash(UUID id) {
        return record(id).getArgsHash();
    }

    private ResultActions confirm(String token, UUID id, String argsHash) throws Exception {
        return mvc.perform(post("/api/v1/pending-actions/" + id + "/confirm")
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON).content("{\"argsHash\":\"" + argsHash + "\"}"));
    }

    private ResultActions confirm(UUID id) throws Exception {
        return confirm(aliceToken, id, hash(id));
    }

    private ResultActions reject(String token, UUID id) throws Exception {
        return mvc.perform(post("/api/v1/pending-actions/" + id + "/reject").header("Authorization", "Bearer " + token));
    }

    private ResultActions read(String token, String path) throws Exception {
        return mvc.perform(get("/api/v1/pending-actions" + path).header("Authorization", "Bearer " + token));
    }

    private BigDecimal balance() {
        return jdbc.queryForObject("SELECT account_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, alice);
    }

    private int count(String table) {
        return jdbc.queryForObject("SELECT count(*) FROM " + table + " WHERE user_id = ?", Integer.class, alice);
    }

    private List<String> auditEvents(UUID id) {
        return jdbc.queryForList("SELECT event FROM agent_audit_log WHERE pending_action_id = ? ORDER BY id", String.class, id);
    }

    private void assertNothingTraded() {
        assertThat(count("trade_orders")).isZero();
        assertThat(count("trade_records")).isZero();
        assertThat(count("user_positions")).isZero();
        assertThat(balance()).isEqualByComparingTo("10000.00");
    }

    // ---- 市价单 ----

    @Test
    void confirmingMarketBuyExecutesAtServerPrice() throws Exception {
        UUID id = market("buy", "100");
        confirm(id)
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("executed"))
                .andExpect(jsonPath("$.executedPrice").value(10.0))
                .andExpect(jsonPath("$.executedAmount").value(1000.0));

        assertThat(balance()).isEqualByComparingTo("9000.00");
        assertThat(jdbc.queryForObject("SELECT idempotency_key FROM trade_orders WHERE user_id = ?", String.class, alice))
                .isEqualTo(id.toString());
        assertThat(jdbc.queryForObject("SELECT status FROM trade_orders WHERE user_id = ?", String.class, alice)).isEqualTo("EXECUTED");
        assertThat(count("trade_records")).isOne();
        assertThat(auditEvents(id)).containsExactly("created", "executed");
    }

    @Test
    void confirmingMarketSellExecutes() throws Exception {
        data.position(alice, STOCK, "100", "8.00");
        UUID id = market("sell", "40");
        confirm(id).andExpect(jsonPath("$.status").value("executed"));
        assertThat(balance()).isEqualByComparingTo("10400.00");
        assertThat(jdbc.queryForObject("SELECT quantity FROM user_positions WHERE user_id = ?", BigDecimal.class, alice))
                .isEqualByComparingTo("60");
    }

    @Test
    void deviationOfExactlyOnePercentPassesInBothDirections() throws Exception {
        for (String price : List.of("10.100", "9.900")) {
            data.quote(STOCK, "10.00");
            UUID id = market("buy", "1");
            data.quote(STOCK, price);
            confirm(id).andExpect(jsonPath("$.status").value("executed"))
                    .andExpect(jsonPath("$.executedPrice").value(Double.parseDouble(price)));
        }
    }

    @Test
    void deviationAboveOnePercentVoidsBuyAndSellWithoutTrading() throws Exception {
        for (String price : List.of("10.101", "9.899")) {
            for (String side : List.of("buy", "sell")) {
                jdbc.update("DELETE FROM user_positions WHERE user_id = ?", alice);
                data.position(alice, STOCK, "1", "8.00");
                data.quote(STOCK, "10.00");
                UUID id = market(side, "1");
                jdbc.update("DELETE FROM user_positions WHERE user_id = ?", alice);
                data.quote(STOCK, price);
                confirm(id).andExpect(status().isOk()).andExpect(jsonPath("$.status").value("price_changed"));
                assertNothingTraded();
                assertThat(auditEvents(id)).containsExactly("created", "price_changed");
                // 作废之后不能再确认
                confirm(id).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("pending_action_not_pending"));
            }
        }
    }

    @Test
    void missingQuoteAtConfirmFails() throws Exception {
        UUID id = market("buy", "1");
        jdbc.update("DELETE FROM latest_quote WHERE symbol = ?", STOCK);
        confirm(id).andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("failed"))
                .andExpect(jsonPath("$.errorCode").value("quote_not_found"));
        assertNothingTraded();
        assertThat(auditEvents(id)).containsExactly("created", "failed");
    }

    @Test
    void insufficientFundsAtConfirmRollBackAndCannotBeRetried() throws Exception {
        UUID id = market("buy", "100");
        jdbc.update("UPDATE user_assets SET account_balance = 1 WHERE user_id = ?", alice);
        confirm(id).andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("failed"))
                .andExpect(jsonPath("$.errorCode").value("insufficient_balance"));
        assertThat(balance()).isEqualByComparingTo("1");
        assertThat(count("trade_orders")).isZero();

        jdbc.update("UPDATE user_assets SET account_balance = 10000 WHERE user_id = ?", alice);
        confirm(id).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("pending_action_not_pending"));
        assertThat(count("trade_orders")).isZero();
    }

    @Test
    void insufficientPositionAtConfirmFails() throws Exception {
        data.position(alice, STOCK, "10", "8.00");
        UUID id = market("sell", "10");
        jdbc.update("DELETE FROM user_positions WHERE user_id = ?", alice);
        confirm(id).andExpect(jsonPath("$.status").value("failed"))
                .andExpect(jsonPath("$.errorCode").value("insufficient_position"));
        assertNothingTraded();
    }

    // ---- 限价单和撤单 ----

    @Test
    void confirmingLimitOrderCreatesLinkedPendingOrderWithoutSettling() throws Exception {
        UUID id = limit("buy", "10", "9.5");
        confirm(id).andExpect(jsonPath("$.status").value("executed")).andExpect(jsonPath("$.createdOrderId").isNumber());
        assertThat(jdbc.queryForObject("SELECT status FROM pending_orders WHERE user_id = ?", String.class, alice)).isEqualTo("pending");
        assertThat(jdbc.queryForObject("SELECT idempotency_key FROM trade_orders WHERE user_id = ?", String.class, alice))
                .isEqualTo(id.toString());
        assertThat(balance()).as("限价买单冻结 10 × 9.5，还没有成交").isEqualByComparingTo("9905.00");
        assertThat(jdbc.queryForObject("SELECT frozen_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, alice))
                .isEqualByComparingTo("95.00");
    }

    @Test
    void limitOrderIgnoresDeviation() throws Exception {
        UUID id = limit("buy", "1", "9.5");
        data.quote(STOCK, "50");
        confirm(id).andExpect(jsonPath("$.status").value("executed"));
    }

    @Test
    void cancelConfirmsAndFailsWhenOrderIsGone() throws Exception {
        confirm(limit("buy", "1", "9.5")).andExpect(status().isOk());
        int order = jdbc.queryForObject("SELECT pending_order_id FROM pending_orders WHERE user_id = ?", Integer.class, alice);

        UUID cancel = UUID.fromString(creator.cancelOrder(alice, origin(), new CancelOrderRequest(order)).id());
        read(aliceToken, "/" + cancel)
                .andExpect(jsonPath("$.stockNumber").value(STOCK))
                .andExpect(jsonPath("$.side").value("buy"))
                .andExpect(jsonPath("$.targetOrderId").value(order));
        UUID second = UUID.fromString(creator.cancelOrder(alice, origin(), new CancelOrderRequest(order)).id());

        confirm(cancel).andExpect(jsonPath("$.status").value("executed"));
        assertThat(jdbc.queryForObject("SELECT status FROM pending_orders WHERE pending_order_id = ?", String.class, order)).isEqualTo("cancelled");
        assertThat(jdbc.queryForObject("SELECT status FROM trade_orders WHERE user_id = ?", String.class, alice)).isEqualTo("CANCELLED");

        // 同一张挂单的第二条撤单：挂单已经不是挂单中了
        confirm(second).andExpect(jsonPath("$.status").value("failed")).andExpect(jsonPath("$.errorCode").value("order_not_found"));
    }

    // ---- 自选 ----

    @Test
    void watchlistConfirmIsIdempotentAgainstManualChanges() throws Exception {
        UUID add = UUID.fromString(creator.addToWatchlist(alice, origin(), new WatchlistActionRequest(STOCK)).id());
        UUID addAgain = UUID.fromString(creator.addToWatchlist(alice, origin(), new WatchlistActionRequest(STOCK)).id());
        confirm(add).andExpect(jsonPath("$.status").value("executed"));
        assertThat(count("user_pick_stock")).isOne();
        // 创建之后用户已经手动加过：仍然算成功
        confirm(addAgain).andExpect(jsonPath("$.status").value("executed"));
        assertThat(count("user_pick_stock")).isOne();

        UUID remove = UUID.fromString(creator.removeFromWatchlist(alice, origin(), new WatchlistActionRequest(STOCK)).id());
        UUID removeAgain = UUID.fromString(creator.removeFromWatchlist(alice, origin(), new WatchlistActionRequest(STOCK)).id());
        confirm(remove).andExpect(jsonPath("$.status").value("executed"));
        confirm(removeAgain).andExpect(jsonPath("$.status").value("executed"));
        assertThat(count("user_pick_stock")).isZero();
    }

    // ---- 重放、过期、哈希 ----

    @Test
    void replayFailsAndTradesOnlyOnce() throws Exception {
        UUID id = market("buy", "100");
        String hash = hash(id);
        confirm(aliceToken, id, hash).andExpect(jsonPath("$.status").value("executed"));
        confirm(aliceToken, id, hash).andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("pending_action_not_pending"));
        assertThat(count("trade_orders")).isOne();
        assertThat(balance()).isEqualByComparingTo("9000.00");
    }

    @Test
    void expiredRecordCannotBeConfirmedOrRejected() throws Exception {
        UUID id = market("buy", "1");
        String hash = hash(id);
        jdbc.update("UPDATE agent_pending_action SET expires_at = clock_timestamp() - interval '1 second' WHERE id = ?", id);
        confirm(aliceToken, id, hash).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("pending_action_expired"));
        reject(aliceToken, id).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("pending_action_expired"));
        read(aliceToken, "/" + id).andExpect(jsonPath("$.status").value("expired"));
        read(aliceToken, "?status=pending").andExpect(jsonPath("$.items", hasSize(0)));
        read(aliceToken, "?status=expired").andExpect(jsonPath("$.items", hasSize(1)));
        assertNothingTraded();
    }

    @Test
    void expiredErrorDoesNotDependOnTheSweeper() throws Exception {
        UUID id = market("buy", "1");
        String hash = hash(id);
        jdbc.update("UPDATE agent_pending_action SET expires_at = clock_timestamp() - interval '1 second' WHERE id = ?", id);
        sweeper.expireOverdue();
        assertThat(record(id).getStatus()).isEqualTo("expired");
        confirm(aliceToken, id, hash).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("pending_action_expired"));
        reject(aliceToken, id).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("pending_action_expired"));
    }

    @Test
    void wrongHashFailsAndLeavesRecordPending() throws Exception {
        UUID id = market("buy", "1");
        confirm(aliceToken, id, "0".repeat(64)).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("args_hash_mismatch"));
        assertThat(record(id).getStatus()).isEqualTo("pending");
        assertNothingTraded();
        confirm(aliceToken, id, "not-a-hash").andExpect(status().isBadRequest());
        confirm(id).andExpect(jsonPath("$.status").value("executed"));
    }

    // ---- 跨用户 ----

    @Test
    void othersCannotReadConfirmOrReject() throws Exception {
        UUID id = market("buy", "1");
        String hash = hash(id);
        for (String token : List.of(bobToken, adminToken)) {
            read(token, "/" + id).andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("pending_action_not_found"));
            confirm(token, id, hash).andExpect(status().isNotFound());
            reject(token, id).andExpect(status().isNotFound());
            read(token, "").andExpect(jsonPath("$.items", hasSize(0)));
        }
        assertThat(record(id).getStatus()).isEqualTo("pending");
        assertNothingTraded();
        confirm(aliceToken, UUID.randomUUID(), hash).andExpect(status().isNotFound());
    }

    @Test
    void anonymousIsRejected() throws Exception {
        UUID id = market("buy", "1");
        mvc.perform(post("/api/v1/pending-actions/" + id + "/confirm")
                        .contentType(MediaType.APPLICATION_JSON).content("{\"argsHash\":\"" + hash(id) + "\"}"))
                .andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/pending-actions")).andExpect(status().isUnauthorized());
        assertNothingTraded();
    }

    @Test
    void serviceCallsAreRefusedEvenWithAValidUserJwt() throws Exception {
        UUID id = market("buy", "1");
        mvc.perform(post("/api/v1/pending-actions/" + id + "/confirm")
                        .header("Authorization", "Bearer " + aliceToken)
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .contentType(MediaType.APPLICATION_JSON).content("{\"argsHash\":\"" + hash(id) + "\"}"))
                .andExpect(status().isForbidden());
        mvc.perform(post("/api/v1/pending-actions/" + id + "/reject")
                        .header("Authorization", "Bearer " + aliceToken)
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken))
                .andExpect(status().isForbidden());
        for (String path : List.of("", "/" + id)) {
            mvc.perform(get("/api/v1/pending-actions" + path)
                            .header("Authorization", "Bearer " + aliceToken)
                            .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken))
                    .andExpect(status().isForbidden());
        }
        assertThat(record(id).getStatus()).isEqualTo("pending");
        assertNothingTraded();
    }

    // ---- 并发和故障 ----

    @Test
    void concurrentConfirmsTradeOnlyOnce() throws Exception {
        UUID id = market("buy", "100");
        String hash = hash(id);
        int threads = 8;
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch start = new CountDownLatch(1);
        try {
            List<Future<String>> results = new ArrayList<>();
            for (int i = 0; i < threads; i++) {
                results.add(pool.submit(() -> {
                    start.await();
                    try {
                        return confirmer.confirm(alice, id, hash).status();
                    } catch (AgentApiException e) {
                        return e.error().code();
                    }
                }));
            }
            start.countDown();
            List<String> outcomes = new ArrayList<>();
            for (Future<String> result : results) {
                outcomes.add(result.get(30, TimeUnit.SECONDS));
            }
            assertThat(outcomes).filteredOn("executed"::equals).hasSize(1);
            assertThat(outcomes).filteredOn("pending_action_not_pending"::equals).hasSize(threads - 1);
        } finally {
            pool.shutdownNow();
        }
        assertThat(count("trade_orders")).isOne();
        assertThat(count("trade_records")).isOne();
        assertThat(balance()).isEqualByComparingTo("9000.00");
        assertThat(auditEvents(id)).containsExactly("created", "executed");
    }

    @Test
    void crashBeforeTradingLeavesRecordPending() throws Exception {
        UUID id = market("buy", "100");
        doThrow(new IllegalStateException("模拟故障")).when(quotes).latest(any());
        confirm(id).andExpect(status().isInternalServerError());
        reset(quotes);
        assertThat(record(id).getStatus()).as("抢占一起回滚").isEqualTo("pending");
        assertNothingTraded();
    }

    @Test
    void crashAfterSettlingRollsEverythingBack() throws Exception {
        UUID id = market("buy", "100");
        doThrow(new IllegalStateException("模拟故障")).when(tradeRecords).createTradeRecord(any());
        confirm(id).andExpect(status().isInternalServerError());
        reset(tradeRecords);

        assertThat(record(id).getStatus()).isEqualTo("pending");
        assertNothingTraded();
        assertThat(auditEvents(id)).containsExactly("created");
        // 没有过期就还能再确认
        confirm(id).andExpect(jsonPath("$.status").value("executed"));
        assertThat(count("trade_orders")).isOne();
    }

    @Test
    void failureBuildingTheResponseRollsBackTheTrade() throws Exception {
        UUID id = market("buy", "100");
        doThrow(new IllegalStateException("模拟故障")).when(market).latestTick(any());
        confirm(id).andExpect(status().isInternalServerError());
        reset(market);
        assertThat(record(id).getStatus()).isEqualTo("pending");
        assertNothingTraded();
    }

    @Test
    void failureMarkDoesNotOverwriteAnExecutedRecord() throws Exception {
        UUID id = market("buy", "1");
        confirm(id).andExpect(jsonPath("$.status").value("executed"));
        // 请求 A 回滚后、标失败前，请求 B 已经确认成功
        assertThat(confirmer.markFailed(alice, id, "insufficient_balance").getStatus()).isEqualTo("executed");
        assertThat(record(id).getStatus()).isEqualTo("executed");
        assertThat(record(id).getErrorCode()).isNull();
        assertThat(auditEvents(id)).containsExactly("created", "executed");
    }

    @Test
    void tradeOrdersRejectADuplicateKey() {
        for (int i = 0; i < 2; i++) {
            jdbc.update("INSERT INTO trade_orders (user_id, symbol, status) VALUES (?, ?, 'PENDING')", alice, STOCK);
        }
        String sql = "INSERT INTO trade_orders (user_id, symbol, status, idempotency_key) VALUES (?, ?, 'PENDING', 'same')";
        jdbc.update(sql, alice, STOCK);
        assertThatThrownBy(() -> jdbc.update(sql, alice, STOCK)).isInstanceOf(DuplicateKeyException.class);
    }

    // ---- 拒绝 ----

    @Test
    void rejectIsFinalAndIdempotent() throws Exception {
        UUID id = market("buy", "1");
        reject(aliceToken, id).andExpect(status().isOk()).andExpect(jsonPath("$.status").value("rejected"));
        reject(aliceToken, id).andExpect(status().isOk()).andExpect(jsonPath("$.status").value("rejected"));
        confirm(id).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("pending_action_not_pending"));
        assertNothingTraded();
        assertThat(auditEvents(id)).containsExactly("created", "rejected");

        UUID executed = market("buy", "1");
        confirm(executed).andExpect(status().isOk());
        reject(aliceToken, executed).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("pending_action_not_pending"));
    }

    // ---- 查看 ----

    @Test
    void viewComesFromTheServer() throws Exception {
        UUID id = market("buy", "100");
        read(aliceToken, "/" + id)
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.actionType").value("place_order"))
                .andExpect(jsonPath("$.status").value("pending"))
                .andExpect(jsonPath("$.stockNumber").value(STOCK))
                .andExpect(jsonPath("$.stockName").value("确认测试"))
                .andExpect(jsonPath("$.side").value("buy"))
                .andExpect(jsonPath("$.orderType").value("market"))
                .andExpect(jsonPath("$.quantity").value(100))
                .andExpect(jsonPath("$.referencePrice").value(10.0))
                .andExpect(jsonPath("$.latestPrice").value(10.0))
                .andExpect(jsonPath("$.estimatedAmount").value(1000.0))
                .andExpect(jsonPath("$.argsHash").value(hash(id)))
                .andExpect(jsonPath("$.expiresAt").isNotEmpty())
                .andExpect(jsonPath("$.serverTime").isNotEmpty());
        read(aliceToken, "/not-a-uuid").andExpect(status().isBadRequest());
    }

    @Test
    void listFiltersByStatus() throws Exception {
        UUID executed = market("buy", "1");
        confirm(executed).andExpect(status().isOk());
        UUID pending = limit("buy", "1", "9");
        read(aliceToken, "?status=pending").andExpect(jsonPath("$.items[*].id", contains(pending.toString())));
        read(aliceToken, "?status=executed").andExpect(jsonPath("$.items[*].id", contains(executed.toString())));
        read(aliceToken, "").andExpect(jsonPath("$.items", hasSize(2))).andExpect(jsonPath("$.serverTime").isNotEmpty());
        read(aliceToken, "?status=bogus").andExpect(status().isBadRequest());
        read(aliceToken, "?limit=0").andExpect(status().isBadRequest());
    }

    // ---- 定时任务 ----

    @Test
    void sweeperExpiresOverdueRecordsOnly() {
        UUID overdue = market("buy", "1");
        UUID live = market("buy", "1");
        jdbc.update("UPDATE agent_pending_action SET expires_at = clock_timestamp() - interval '1 second' WHERE id = ?", overdue);

        assertThat(sweeper.expireOverdue()).isGreaterThanOrEqualTo(1);
        assertThat(record(overdue).getStatus()).isEqualTo("expired");
        assertThat(record(live).getStatus()).isEqualTo("pending");
        assertThat(auditEvents(overdue)).containsExactly("created", "expired");
        assertThat(auditEvents(live)).containsExactly("created");
    }

    @Test
    void purgeOnlyRemovesOldFinishedRecordsAndAudit() {
        UUID oldFinished = market("buy", "1");
        UUID oldPending = market("buy", "1");
        UUID recent = market("buy", "1");
        jdbc.update("UPDATE agent_pending_action SET status = 'rejected' WHERE id IN (?, ?)", oldFinished, recent);
        jdbc.update("UPDATE agent_pending_action SET updated_at = clock_timestamp() - interval '181 days' WHERE id IN (?, ?)", oldFinished, oldPending);
        jdbc.update("UPDATE agent_audit_log SET created_at = clock_timestamp() - interval '181 days' WHERE pending_action_id = ?", oldFinished);

        sweeper.purgeOld();

        assertThat(repo.find(alice, oldFinished)).isEmpty();
        assertThat(repo.find(alice, oldPending)).as("还没结束的不删").isPresent();
        assertThat(repo.find(alice, recent)).isPresent();
        assertThat(auditEvents(oldFinished)).isEmpty();
        assertThat(auditEvents(recent)).containsExactly("created");
    }
}
