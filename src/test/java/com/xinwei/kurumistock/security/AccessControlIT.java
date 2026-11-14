package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.controller.UserController;
import com.xinwei.kurumistock.controller.UserManagementController;
import com.xinwei.kurumistock.controller.UserRoleController;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.annotation.AnnotatedElementUtils;
import org.springframework.http.HttpMethod;
import org.springframework.http.client.ClientHttpRequestFactory;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.authentication.TestingAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.util.AntPathMatcher;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.context.WebApplicationContext;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;

import java.lang.reflect.Method;
import java.math.BigDecimal;
import java.sql.Timestamp;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.hasItem;
import static org.hamcrest.Matchers.not;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 按记录 ID 操作、管理员接口、全量列表、聊天窗口和公开资料的访问控制。
 * alice 是攻击者，bob 是被攻击者；每个用例都先确认攻击被拒绝，再确认数据没变。
 */
class AccessControlIT extends IntegrationTest {

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @org.springframework.beans.factory.annotation.Value("${app.agent.service-token}") String serviceToken;
    @Autowired JdbcTemplate jdbc;
    @Autowired RequestMappingHandlerMapping handlerMapping;
    @Autowired UserRoleController userRoleController;
    @Autowired UserManagementController userManagementController;
    @Autowired UserController userController;
    @Autowired RestTemplate restTemplate;

    MockMvc mvc;
    int alice;
    int bob;
    String aliceToken;
    String bobToken;
    String adminToken;

    @Test
    void quoteStreamRequiresLoginAndCannotMutateAnotherUsersData() throws Exception {
        var before = jdbc.queryForList("SELECT * FROM user_assets WHERE user_id = ?", bob);
        mvc.perform(get("/api/market/quotes/stream").param("symbols", "000001"))
                .andExpect(status().isUnauthorized());
        // 报价是公开市场数据，无用户归属参数；无效订阅会拒绝，且不改用户资产。
        mvc.perform(get("/api/market/quotes/stream").param("symbols", "bad!")
                .header("Authorization", "Bearer " + aliceToken)).andExpect(status().isBadRequest());
        assertThat(jdbc.queryForList("SELECT * FROM user_assets WHERE user_id = ?", bob)).isEqualTo(before);
    }

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        alice = data.newUser().getUserId();
        bob = data.newUser().getUserId();
        aliceToken = tokenService.issue(alice, "alice", false);
        bobToken = tokenService.issue(bob, "bob", false);
        adminToken = tokenService.issue(data.newUser().getUserId(), "admin", true);
    }

    private MockHttpServletRequestBuilder as(String token, MockHttpServletRequestBuilder request) {
        return request.header("Authorization", "Bearer " + token);
    }

    @Test
    void agentDelegationCannotTradeConfirmOrMintAnotherDelegation() throws Exception {
        String delegated = data.delegate(aliceToken);
        mvc.perform(json(delegated, post("/api/orders/market"),
                        "{\"stockNumber\":\"000001\",\"side\":\"buy\",\"quantity\":100}"))
                .andExpect(status().isUnauthorized());
        mvc.perform(json(delegated, post("/api/v1/pending-actions/" + java.util.UUID.randomUUID() + "/confirm"),
                        "{\"argsHash\":\"" + "a".repeat(64) + "\"}"))
                .andExpect(status().isUnauthorized());
        mvc.perform(as(delegated, post("/api/v1/agent/delegations"))).andExpect(status().isUnauthorized());
        mvc.perform(json(aliceToken, post("/api/v1/agent/delegations"), "{\"userId\":" + bob + "}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.expiresAt").isNumber());
    }

    /** 任务令牌（ADR 0029）只能读和记忆：交易、确认、签发委托、换取授权、propose 一律拒绝。 */
    @Test
    void taskTokenCannotTradeConfirmMintDelegationExchangeOrPropose() throws Exception {
        String taskToken = data.taskGrant(aliceToken, "a".repeat(32)).token();
        mvc.perform(json(taskToken, post("/api/orders/market"),
                        "{\"stockNumber\":\"000001\",\"side\":\"buy\",\"quantity\":100}"))
                .andExpect(status().isUnauthorized());
        mvc.perform(json(taskToken, post("/api/v1/pending-actions/" + java.util.UUID.randomUUID() + "/confirm"),
                        "{\"argsHash\":\"" + "a".repeat(64) + "\"}"))
                .andExpect(status().isUnauthorized());
        mvc.perform(as(taskToken, post("/api/v1/agent/delegations"))).andExpect(status().isUnauthorized());
        // 内部接口：不能再换授权（只收委托）、不能 propose；读和记忆是它的本职
        var internal = (java.util.function.Function<MockHttpServletRequestBuilder, MockHttpServletRequestBuilder>) request ->
                as(taskToken, request).header(com.xinwei.kurumistock.agent.AgentApi.SERVICE_TOKEN_HEADER, serviceToken);
        mvc.perform(internal.apply(post(com.xinwei.kurumistock.agent.AgentApi.TASK_GRANTS_PATH))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"taskId\":\"" + "b".repeat(32) + "\",\"scopes\":[\"read\"]}"))
                .andExpect(status().isForbidden());
        mvc.perform(internal.apply(post(com.xinwei.kurumistock.agent.AgentApi.PREFIX + "/pending-actions/watchlist-additions"))
                        .contentType(MediaType.APPLICATION_JSON).header("Idempotency-Key", "k1")
                        .content("{\"stockNumber\":\"000001\"}"))
                .andExpect(status().isForbidden());
        mvc.perform(internal.apply(get(com.xinwei.kurumistock.agent.AgentApi.PREFIX + "/account")))
                .andExpect(status().isNotFound());
    }

    @Test
    void healthProbesAreUnavailableThroughBusinessApi() throws Exception {
        for (String path : List.of("/actuator/health/readiness", "/actuator/health/liveness")) {
            mvc.perform(get(path)).andExpect(status().isNotFound());
            mvc.perform(as(aliceToken, get(path))).andExpect(status().isNotFound());
            mvc.perform(as(adminToken, get(path))).andExpect(status().isNotFound());
        }
    }

    private MockHttpServletRequestBuilder json(String token, MockHttpServletRequestBuilder request, String body) {
        return as(token, request).contentType(MediaType.APPLICATION_JSON).content(body);
    }

    private int insert(String sql, Object... args) {
        return jdbc.queryForObject(sql, Integer.class, args);
    }

    private int count(String table, String idColumn, int id) {
        return jdbc.queryForObject("SELECT count(*) FROM " + table + " WHERE " + idColumn + " = ?", Integer.class, id);
    }

    @Test
    void positionsOfOthersCannotBeReadOrChanged() throws Exception {
        int position = insert("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, status) "
                + "VALUES (?, '000001', 100, 10, 'open') RETURNING position_id", bob);
        String body = """
                {"userId":%d,"symbol":"000001","quantity":1,"entryPrice":1,"status":"open"}""".formatted(alice);

        mvc.perform(json(aliceToken, put("/api/user_positions/" + position), body)).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, delete("/api/user_positions/" + position))).andExpect(status().isForbidden());
        mvc.perform(json(aliceToken, put("/wxstock/user_positions/" + position), body)).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, delete("/wxstock/user_positions/" + position))).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, get("/api/user_positions/user/" + bob))).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, get("/api/user_positions/export/" + bob))).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, get("/wxstock/user_positions/export/" + bob))).andExpect(status().isForbidden());
        assertThat(jdbc.queryForObject("SELECT quantity FROM user_positions WHERE position_id = ?", Integer.class, position))
                .isEqualTo(100);
    }

    @Test
    void usersCannotCreateOrEditOwnPositions() throws Exception {
        // 持仓只能由交易结算修改：自己造出持仓或改大数量，再用市价单卖出就能换到真钱
        int position = insert("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, status) "
                + "VALUES (?, '000001', 100, 10, 'open') RETURNING position_id", alice);
        String mint = """
                {"userId":%d,"symbol":"000002","quantity":1000000,"entryPrice":0.01,"status":"open"}""".formatted(alice);
        String mintExisting = """
                {"userId":%d,"symbol":"000001","quantity":1000000,"entryPrice":0.01,"status":"open"}""".formatted(alice);
        String inflate = """
                {"symbol":"000001","quantity":1000000,"entryPrice":0.01,"status":"open"}""";

        for (String base : new String[]{"/api/user_positions", "/wxstock/user_positions"}) {
            mvc.perform(json(aliceToken, post(base), mint)).andExpect(status().isForbidden());
            mvc.perform(json(aliceToken, post(base), mintExisting)).andExpect(status().isForbidden());
            mvc.perform(json(aliceToken, put(base + "/" + position), inflate)).andExpect(status().isForbidden());
            mvc.perform(as(aliceToken, delete(base + "/" + position))).andExpect(status().isForbidden());
        }

        assertThat(jdbc.queryForList("SELECT symbol FROM user_positions WHERE user_id = ?", String.class, alice))
                .containsExactly("000001");
        assertThat(jdbc.queryForMap("SELECT quantity, entry_price FROM user_positions WHERE position_id = ?", position))
                .containsEntry("quantity", new BigDecimal("100.00"))
                .containsEntry("entry_price", new BigDecimal("10.000"));

        // 本人仍然可以查看和导出自己的持仓
        mvc.perform(as(aliceToken, get("/api/user_positions/user/" + alice)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(1));
        mvc.perform(as(aliceToken, get("/api/user_positions/export/" + alice)))
                .andExpect(status().isOk())
                .andExpect(header().string("Content-Disposition", "attachment; filename=\"user_positions_" + alice + ".txt\""))
                .andExpect(content().string(containsString(position + " | 000001 | 100.00")));
    }

    @Test
    void adminsCanCorrectPositions() throws Exception {
        for (String base : new String[]{"/api/user_positions", "/wxstock/user_positions"}) {
            int position = insert("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, status) "
                    + "VALUES (?, '000001', 100, 10, 'open') RETURNING position_id", bob);

            // 修正时也不能把记录转给别人：所有者以数据库里的为准
            mvc.perform(json(adminToken, put(base + "/" + position), """
                    {"userId":%d,"symbol":"000001","quantity":50,"entryPrice":10,"status":"open"}""".formatted(alice)))
                    .andExpect(status().isOk());
            assertThat(jdbc.queryForMap("SELECT user_id, quantity FROM user_positions WHERE position_id = ?", position))
                    .as(base).containsEntry("user_id", bob)
                    .containsEntry("quantity", new BigDecimal("50.00"));

            mvc.perform(as(adminToken, delete(base + "/" + position))).andExpect(status().isOk());
            assertThat(count("user_positions", "position_id", position)).as(base).isZero();

            mvc.perform(json(adminToken, post(base), """
                    {"userId":%d,"symbol":"000002","quantity":10,"entryPrice":5,"status":"open"}""".formatted(bob)))
                    .andExpect(status().isOk());
            assertThat(jdbc.queryForList("SELECT symbol FROM user_positions WHERE user_id = ?", String.class, bob))
                    .as(base).containsExactly("000002");
            jdbc.update("DELETE FROM user_positions WHERE user_id = ?", bob);
        }
    }

    @Test
    void tradeRecordsOfOthersAreHidden() throws Exception {
        int trade = insert("INSERT INTO trade_records (user_id, symbol, trade_type, quantity, price, status) "
                + "VALUES (?, '000001', 'buy', 100, 10, 'EXECUTED') RETURNING trade_id", bob);

        mvc.perform(as(aliceToken, get("/api/trade-records/" + trade))).andExpect(status().isNotFound());
        mvc.perform(as(aliceToken, get("/api/trade-records/user/" + bob))).andExpect(status().isForbidden());
        mvc.perform(json(aliceToken, put("/api/trade-records/" + trade), """
                {"userId":%d,"symbol":"000001","price":1}""".formatted(alice))).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, delete("/api/trade-records/" + trade))).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, get("/api/trade-records/export").param("tradeIds", String.valueOf(trade))))
                .andExpect(status().isNotFound());
        mvc.perform(as(aliceToken, get("/api/trade-records/print").param("tradeIds", String.valueOf(trade))))
                .andExpect(status().isNotFound());
        assertThat(count("trade_records", "trade_id", trade)).isOne();

        mvc.perform(as(bobToken, get("/api/trade-records/" + trade))).andExpect(status().isOk());
        mvc.perform(as(adminToken, get("/api/trade-records/" + trade))).andExpect(status().isOk());
    }

    @Test
    void usersCannotForgeOwnTradeRecords() throws Exception {
        // 交易记录只由交易流程写入：本人也不能新增、修改、删除，否则可以伪造交易历史
        int trade = insert("INSERT INTO trade_records (user_id, symbol, trade_type, quantity, price, status) "
                + "VALUES (?, '000001', 'buy', 100, 10, 'EXECUTED') RETURNING trade_id", alice);

        mvc.perform(json(aliceToken, post("/api/trade-records"), """
                {"userId":%d,"symbol":"000002","tradeType":"buy","quantity":1000000,"price":0.01,"status":"EXECUTED"}"""
                .formatted(alice))).andExpect(status().isForbidden());
        mvc.perform(json(aliceToken, put("/api/trade-records/" + trade), """
                {"symbol":"000001","tradeType":"sell","quantity":100,"price":99999,"status":"EXECUTED"}"""))
                .andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, delete("/api/trade-records/" + trade))).andExpect(status().isForbidden());

        assertThat(jdbc.queryForList("SELECT trade_id FROM trade_records WHERE user_id = ?", Integer.class, alice))
                .containsExactly(trade);
        assertThat(jdbc.queryForMap("SELECT trade_type, price FROM trade_records WHERE trade_id = ?", trade))
                .containsEntry("trade_type", "buy");
        assertThat(jdbc.queryForObject("SELECT price FROM trade_records WHERE trade_id = ?", BigDecimal.class, trade))
                .isEqualByComparingTo("10");

        // 本人仍然可以查看、导出自己的交易记录
        mvc.perform(as(aliceToken, get("/api/trade-records/user/" + alice)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(1));
        mvc.perform(as(aliceToken, get("/api/trade-records/export").param("tradeIds", String.valueOf(trade))))
                .andExpect(status().isOk());
    }

    @Test
    void adminsCanCorrectTradeRecords() throws Exception {
        int trade = insert("INSERT INTO trade_records (user_id, symbol, trade_type, quantity, price, status) "
                + "VALUES (?, '000001', 'buy', 100, 10, 'EXECUTED') RETURNING trade_id", bob);

        // 修正时不能把记录转给别人：所有者以数据库里的为准
        mvc.perform(json(adminToken, put("/api/trade-records/" + trade), """
                {"userId":%d,"symbol":"000001","tradeType":"buy","quantity":100,"price":11,"status":"EXECUTED"}"""
                .formatted(alice))).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT user_id FROM trade_records WHERE trade_id = ?", Integer.class, trade))
                .isEqualTo(bob);
        assertThat(jdbc.queryForObject("SELECT price FROM trade_records WHERE trade_id = ?", BigDecimal.class, trade))
                .isEqualByComparingTo("11");

        mvc.perform(as(adminToken, delete("/api/trade-records/" + trade))).andExpect(status().isOk());
        assertThat(count("trade_records", "trade_id", trade)).isZero();

        mvc.perform(json(adminToken, post("/api/trade-records"), """
                {"userId":%d,"symbol":"000002","tradeType":"buy","quantity":10,"price":5,"status":"EXECUTED"}"""
                .formatted(bob))).andExpect(status().isOk());
        assertThat(jdbc.queryForList("SELECT symbol FROM trade_records WHERE user_id = ?", String.class, bob))
                .containsExactly("000002");
    }

    @Test
    void pendingOrdersOfOthersAreHidden() throws Exception {
        int order = insert("INSERT INTO pending_orders (user_id, stock_number, side, quantity, limit_price, status) "
                + "VALUES (?, '000001', 'buy', 100, 9, 'pending') RETURNING pending_order_id", bob);

        mvc.perform(as(aliceToken, get("/api/pending-orders/" + order))).andExpect(status().isNotFound());
        mvc.perform(as(aliceToken, put("/api/pending-orders/" + order + "/status").param("status", "cancelled")))
                .andExpect(status().isNotFound());
        mvc.perform(as(aliceToken, delete("/api/pending-orders/" + order))).andExpect(status().isNotFound());
        assertThat(jdbc.queryForObject("SELECT status FROM pending_orders WHERE pending_order_id = ?", String.class, order))
                .isEqualTo("pending");

        mvc.perform(as(bobToken, delete("/api/pending-orders/" + order))).andExpect(status().isOk());
        assertThat(count("pending_orders", "pending_order_id", order)).isZero();
    }

    @Test
    void feedbackAndArticlesOfOthersCannotBeChanged() throws Exception {
        int feedback = insert("INSERT INTO feedback (user_id, type, content) VALUES (?, 'complaint', 'x') "
                + "RETURNING feedback_id", bob);
        int article = insert("INSERT INTO user_articles (user_id, title, content, status) VALUES (?, 't', 'c', 'draft') "
                + "RETURNING article_id", bob);

        mvc.perform(json(aliceToken, put("/api/feedback/" + feedback), """
                {"type":"survey","content":"hacked"}""")).andExpect(status().isNotFound());
        mvc.perform(as(aliceToken, delete("/api/feedback/" + feedback))).andExpect(status().isNotFound());
        mvc.perform(json(aliceToken, put("/api/v1/articles/" + article), """
                {"title":"hacked","content":"x","status":"published"}""")).andExpect(status().isNotFound());
        mvc.perform(as(aliceToken, delete("/api/v1/articles/" + article))).andExpect(status().isNotFound());

        assertThat(jdbc.queryForObject("SELECT content FROM feedback WHERE feedback_id = ?", String.class, feedback))
                .isEqualTo("x");
        assertThat(jdbc.queryForObject("SELECT title FROM user_articles WHERE article_id = ?", String.class, article))
                .isEqualTo("t");

        mvc.perform(as(adminToken, delete("/api/feedback/" + feedback))).andExpect(status().isOk());
        assertThat(count("feedback", "feedback_id", feedback)).isZero();
    }

    @Test
    void adminUserQueryCannotBeBypassedWithOtherMethods() throws Exception {
        for (HttpMethod method : new HttpMethod[]{HttpMethod.GET, HttpMethod.POST, HttpMethod.PUT, HttpMethod.DELETE}) {
            mvc.perform(as(aliceToken, request(method, "/users/query"))).andExpect(status().isForbidden());
            mvc.perform(as(aliceToken, request(method, "/users"))).andExpect(status().isForbidden());
        }
        mvc.perform(as(adminToken, get("/users/query"))).andExpect(status().isOk());
    }

    @Test
    void usersCannotManageUsersOrRoles() throws Exception {
        // 普通用户把自己升成管理员、改别人的资料、删别人，都要被拒绝
        String bobName = jdbc.queryForObject("SELECT username FROM users WHERE user_id = ?", String.class, bob);
        String[][] calls = {
                {"GET", "/api/v1/user-management"},
                {"POST", "/api/v1/user-management"},
                {"PUT", "/api/v1/user-management/" + bob},
                {"DELETE", "/api/v1/user-management/" + bob},
                {"GET", "/api/v1/user-management/export"},
                {"GET", "/api/v1/user-role/user/" + alice},
                {"PUT", "/api/v1/user-role/user/" + alice + "?roleId=1"},
                {"POST", "/api/v1/user-role/add?userId=" + alice + "&roleId=1"},
                {"GET", "/api/v1/user-role/export"},
                {"GET", "/api/v1/user-role/all"},
        };
        String body = """
                {"username":"hacked","email":"hacked@example.invalid","password":"x"}""";
        for (String[] call : calls) {
            mvc.perform(json(aliceToken, request(HttpMethod.valueOf(call[0]), call[1]), body))
                    .andExpect(status().isForbidden());
        }

        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_role_mapping WHERE user_id = ? AND role_id <> 0",
                Integer.class, alice)).isZero();
        assertThat(jdbc.queryForObject("SELECT username FROM users WHERE user_id = ?", String.class, bob))
                .isEqualTo(bobName);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM users WHERE username = 'hacked'", Integer.class)).isZero();
    }

    @Test
    void adminsCanManageRoles() throws Exception {
        mvc.perform(as(adminToken, put("/api/v1/user-role/user/" + bob).param("roleId", "1")))
                .andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT role_id FROM user_role_mapping WHERE user_id = ?", Integer.class, bob))
                .isOne();
        mvc.perform(as(adminToken, get("/api/v1/user-role/all"))).andExpect(status().isOk());
        mvc.perform(as(adminToken, get("/api/v1/user-management/export"))).andExpect(status().isOk());

        // 用户管理的写接口：新增、修改、删除
        mvc.perform(json(adminToken, post("/api/v1/user-management"), """
                {"username":"created-by-admin","email":"created@example.invalid","password":"secret-123"}"""))
                .andExpect(status().isOk());
        int created = jdbc.queryForObject("SELECT user_id FROM users WHERE username = 'created-by-admin'", Integer.class);
        mvc.perform(json(adminToken, put("/api/v1/user-management/" + created), """
                {"username":"renamed-by-admin","email":"created@example.invalid"}""")).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT username FROM users WHERE user_id = ?", String.class, created))
                .isEqualTo("renamed-by-admin");
        mvc.perform(as(adminToken, delete("/api/v1/user-management/" + created))).andExpect(status().isNoContent());
        assertThat(count("users", "user_id", created)).isZero();
    }

    @Test
    void methodSecurityRejectsUsersEvenWithoutPathRules() {
        // HTTP 请求会先被路径规则拦下，证明不了方法上的注解生效。这里绕过过滤器链直接调用控制器，
        // 只剩方法级安全：普通用户被拒绝、数据不变，管理员可以
        SecurityContextHolder.getContext().setAuthentication(
                new TestingAuthenticationToken(String.valueOf(alice), null, "ROLE_USER"));
        try {
            assertThatThrownBy(() -> userRoleController.updateUserRole(alice, 1)).isInstanceOf(AccessDeniedException.class);
            assertThatThrownBy(() -> userManagementController.deleteUser(bob)).isInstanceOf(AccessDeniedException.class);
            assertThatThrownBy(() -> userController.getAllUsers()).isInstanceOf(AccessDeniedException.class);
            assertThat(jdbc.queryForObject("SELECT count(*) FROM user_role_mapping WHERE user_id = ? AND role_id <> 0",
                    Integer.class, alice)).isZero();
            assertThat(count("users", "user_id", bob)).isOne();

            SecurityContextHolder.getContext().setAuthentication(
                    new TestingAuthenticationToken("admin", null, "ROLE_USER", "ROLE_ADMIN"));
            assertThat(userRoleController.getAllUserRoles().getStatusCode().is2xxSuccessful()).isTrue();
        } finally {
            SecurityContextHolder.clearContext();
        }
    }

    @Test
    void handlersBehindAdminPathRulesAreAnnotated() {
        // SecurityConfig 的管理员路径规则只是第二道防线：落在这些路径下的处理方法本身都要标 @PreAuthorize
        String[] adminRules = SecurityConfig.ADMIN_PATHS;
        AntPathMatcher matcher = new AntPathMatcher();
        Set<Method> covered = new HashSet<>();
        List<String> missing = new ArrayList<>();
        handlerMapping.getHandlerMethods().forEach((info, method) -> {
            boolean underAdminRule = info.getPatternValues().stream()
                    .anyMatch(pattern -> Arrays.stream(adminRules).anyMatch(rule -> matcher.match(rule, pattern)));
            if (!underAdminRule) {
                return;
            }
            PreAuthorize pre = AnnotatedElementUtils.findMergedAnnotation(method.getMethod(), PreAuthorize.class);
            if (pre == null || !pre.value().equals("hasRole('ADMIN')")) {
                missing.add(info.getMethodsCondition().getMethods() + " " + info.getPatternValues());
            } else {
                covered.add(method.getMethod());
            }
        });
        assertThat(missing).isEmpty();
        // 防止规则写错导致什么都没扫到：三个控制器的处理方法都要在里面
        assertThat(covered).extracting(m -> m.getDeclaringClass().getSimpleName())
                .contains("UserManagementController", "UserRoleController", "UserController");
        assertThat(covered).hasSizeGreaterThanOrEqualTo(13);
    }

    @Test
    void pendingActionsOfOthersCannotBeReadOrRejected() throws Exception {
        // 确认和并发的越权用例在 PendingActionConfirmIT：确认要自己提交事务，这里的写开关也是关闭的
        var id = jdbc.queryForObject("INSERT INTO agent_pending_action (user_id, action_type, args, args_hash, idempotency_key, expires_at) "
                + "VALUES (?, 'add_to_watchlist', '{\"stockNumber\":\"000001\"}', ?, 'k', clock_timestamp() + interval '1 minute') "
                + "RETURNING id", java.util.UUID.class, bob, "a".repeat(64));

        mvc.perform(as(aliceToken, get("/api/v1/pending-actions"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.items.length()").value(0));
        for (String token : java.util.List.of(aliceToken, adminToken)) {
            mvc.perform(as(token, get("/api/v1/pending-actions/" + id))).andExpect(status().isNotFound());
            mvc.perform(as(token, post("/api/v1/pending-actions/" + id + "/reject"))).andExpect(status().isNotFound());
        }
        assertThat(jdbc.queryForObject("SELECT status FROM agent_pending_action WHERE id = ?", String.class, id)).isEqualTo("pending");
    }

    @Test
    void memoriesOfOthersCannotBeReadOrDeleted() throws Exception {
        long memory = jdbc.queryForObject("INSERT INTO user_memory (user_id, kind, content, source, content_hash) "
                + "VALUES (?, 'fact', 'bob 的事实', 'inferred', 'h') RETURNING memory_id", Long.class, bob);

        mvc.perform(as(aliceToken, get("/api/v1/memories"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.items.length()").value(0));
        mvc.perform(as(aliceToken, delete("/api/v1/memories/" + memory))).andExpect(status().isNotFound());
        mvc.perform(as(aliceToken, delete("/api/v1/memories"))).andExpect(status().isNoContent());
        mvc.perform(as(adminToken, delete("/api/v1/memories/" + memory))).andExpect(status().isNotFound());
        mvc.perform(json(aliceToken, put("/api/v1/memories/settings?userId=" + bob), "{\"enabled\":false,\"deleteAll\":true}"))
                .andExpect(status().isForbidden());
        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_memory WHERE user_id = ?", Integer.class, bob))
                .isEqualTo(1);
    }

    @Test
    void listAllEndpointsAreAdminOnly() throws Exception {
        for (String path : new String[]{"/api/pending-orders", "/api/feedback/", "/api/feedback/export", "/api/feedback/stats"}) {
            mvc.perform(as(aliceToken, get(path))).andExpect(status().isForbidden());
        }
        mvc.perform(as(adminToken, get("/api/pending-orders"))).andExpect(status().isOk());
        mvc.perform(as(adminToken, get("/api/feedback/"))).andExpect(status().isOk());
    }

    @Test
    void usersCannotEditBalancesOrForceExecuteOrders() throws Exception {
        mvc.perform(json(aliceToken, put("/assets"), """
                {"userId":%d,"accountBalance":999999999}""".formatted(alice))).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, delete("/assets/" + alice))).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, post("/api/orders/execute/1"))).andExpect(status().isForbidden());
        mvc.perform(as(aliceToken, get("/assets/" + alice))).andExpect(status().isOk());
    }

    @Test
    void marketDataHasNoHttpWriteEndpoint() throws Exception {
        // 行情只由 marketdata 写入 latest_quote；原来写 stock_data_realtime 的 POST、DELETE /wxstock 已删除，管理员也不能写
        String tick = """
                {"stock_number":"000001","get_time":"2026-10-28 10:00:00","new_price":0.01}""";
        for (String token : new String[]{aliceToken, adminToken}) {
            mvc.perform(json(token, post("/wxstock"), tick)).andExpect(status().is4xxClientError());
            mvc.perform(as(token, delete("/wxstock/000001"))).andExpect(status().is4xxClientError());
        }
        assertThat(jdbc.queryForObject("SELECT count(*) FROM latest_quote WHERE symbol = '000001'", Integer.class)).isZero();
    }

    @Test
    void dashboardDataIsLimitedToOwnAccount() throws Exception {
        // 仪表盘：普通用户取本人资料、余额、持仓、交易记录；全部用户列表只给管理员
        // 给 bob 准备数据，管理员的 200 才能确认返回的确实是 bob 的记录
        jdbc.update("INSERT INTO user_assets (user_id, account_balance) VALUES (?, 1000)", bob);
        jdbc.update("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, status) "
                + "VALUES (?, '000001', 100, 10, 'open')", bob);
        jdbc.update("INSERT INTO trade_records (user_id, symbol, trade_type, quantity, price, status) "
                + "VALUES (?, '000001', 'buy', 100, 10, 'EXECUTED')", bob);
        String[][] own = {{"/users/%d", "$.userId"}, {"/assets/%d", "$.userId"},
                {"/api/user_positions/user/%d", "$[0].userId"}, {"/api/trade-records/user/%d", "$[0].userId"}};
        for (String[] path : own) {
            mvc.perform(as(aliceToken, get(path[0].formatted(alice)))).andExpect(status().isOk());
            mvc.perform(as(aliceToken, get(path[0].formatted(bob)))).andExpect(status().isForbidden());
            mvc.perform(as(adminToken, get(path[0].formatted(bob))))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath(path[1]).value(bob));
        }
        mvc.perform(as(aliceToken, get("/users/" + alice)))
                .andExpect(jsonPath("$.userId").value(alice))
                .andExpect(jsonPath("$.password").doesNotExist());

        mvc.perform(as(aliceToken, get("/api/v1/user-management"))).andExpect(status().isForbidden());
        mvc.perform(as(adminToken, get("/api/v1/user-management"))).andExpect(status().isOk());
    }

    @Test
    void usersCannotWriteSharedContent() throws Exception {
        int news = insert("INSERT INTO news (title, recommend_score) VALUES ('n', 1) RETURNING news_id");
        int source = insert("INSERT INTO rss_sources (name, url) VALUES ('s', 'http://example.invalid/rss') "
                + "RETURNING source_id");
        int article = insert("INSERT INTO rss_articles (title) VALUES ('a') RETURNING article_id");
        int weather = insert("INSERT INTO weather_data (city_name, city_key, date) VALUES ('c', 'k', '2026-10-28') "
                + "RETURNING id");
        jdbc.update("UPDATE news SET update_time = '2026-01-01 00:00:00' WHERE news_id = ?", news);
        // 手动抓取和天气刷新写入的数据没有固定标记，所以比较整张表的行数
        String[] tables = {"news", "rss_sources", "rss_articles", "rss_fetch_logs", "weather_data"};
        Map<String, Integer> before = new HashMap<>();
        for (String table : tables) {
            before.put(table, jdbc.queryForObject("SELECT count(*) FROM " + table, Integer.class));
        }

        String[][] writes = {
                {"PUT", "/news/batch-recommend-score?newsIds=" + news + "&score=9", null},
                {"DELETE", "/news/soft-delete/" + news, null},
                {"POST", "/rss/fetch", null},
                {"POST", "/rss/source", """
                        {"name":"evil","url":"http://example.invalid/evil"}"""},
                {"PUT", "/rss/source/" + source, """
                        {"name":"hacked","url":"http://example.invalid/evil"}"""},
                {"PUT", "/rss/source/" + source + "/disable", null},
                {"POST", "/wxnews/add", """
                        {"title":"evil"}"""},
                {"PUT", "/wxnews/update", """
                        {"article_id":%d,"title":"hacked"}""".formatted(article)},
                {"DELETE", "/wxnews/delete/" + article, null},
                {"POST", "/weather/add", """
                        {"cityName":"evil","cityKey":"evil"}"""},
                {"POST", "/weather/update?key=101010100", null},
                {"DELETE", "/weather/delete/" + weather, null},
        };
        for (String[] w : writes) {
            MockHttpServletRequestBuilder request = request(HttpMethod.valueOf(w[0]), w[1]);
            if (w[2] != null) {
                request = request.contentType(MediaType.APPLICATION_JSON).content(w[2]);
            }
            mvc.perform(as(aliceToken, request)).andExpect(status().isForbidden());
        }

        for (String table : tables) {
            assertThat(jdbc.queryForObject("SELECT count(*) FROM " + table, Integer.class)).as(table)
                    .isEqualTo(before.get(table));
        }
        // 软删除目前只更新 update_time
        assertThat(jdbc.queryForMap("SELECT recommend_score, update_time FROM news WHERE news_id = ?", news))
                .containsEntry("recommend_score", new BigDecimal("1.000"))
                .containsEntry("update_time", Timestamp.valueOf("2026-01-01 00:00:00"));
        assertThat(jdbc.queryForMap("SELECT name, is_active, last_fetch_time, error_count FROM rss_sources WHERE source_id = ?", source))
                .containsEntry("name", "s").containsEntry("is_active", true)
                .containsEntry("last_fetch_time", null).containsEntry("error_count", 0);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM rss_sources WHERE name = 'evil'", Integer.class)).isZero();
        assertThat(jdbc.queryForObject("SELECT title FROM rss_articles WHERE article_id = ?", String.class, article))
                .isEqualTo("a");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM rss_articles WHERE title = 'evil'", Integer.class)).isZero();
        assertThat(count("weather_data", "id", weather)).isOne();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM weather_data WHERE city_key = 'evil'", Integer.class)).isZero();

        // 读接口不受影响（RSS 源列表和抓取记录除外，见 rssSourceListAndFetchLogsAreAdminOnly）
        for (String path : new String[]{"/news/" + news, "/rss/articles", "/rss/article/" + article, "/rss/stats",
                "/wxnews/get/" + article, "/weather/get/" + weather}) {
            mvc.perform(as(aliceToken, get(path))).andExpect(status().isOk());
        }
    }

    @Test
    void adminsCanWriteSharedContent() throws Exception {
        int news = insert("INSERT INTO news (title, recommend_score) VALUES ('n', 1) RETURNING news_id");
        int source = insert("INSERT INTO rss_sources (name, url) VALUES ('s', 'http://example.invalid/rss') "
                + "RETURNING source_id");
        int article = insert("INSERT INTO rss_articles (title) VALUES ('a') RETURNING article_id");
        int weather = insert("INSERT INTO weather_data (city_name, city_key, date) VALUES ('c', 'k', '2026-10-28') "
                + "RETURNING id");
        int todo = insert("INSERT INTO project_todo (title, status) VALUES ('t', 'waiting') RETURNING id");

        mvc.perform(as(adminToken, put("/news/batch-recommend-score")
                .param("newsIds", String.valueOf(news)).param("score", "9"))).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT recommend_score FROM news WHERE news_id = ?", BigDecimal.class, news))
                .isEqualByComparingTo("9");

        mvc.perform(as(adminToken, put("/rss/source/" + source + "/disable"))).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT is_active FROM rss_sources WHERE source_id = ?", Boolean.class, source))
                .isFalse();

        mvc.perform(json(adminToken, put("/wxnews/update"), """
                {"article_id":%d,"title":"edited"}""".formatted(article))).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT title FROM rss_articles WHERE article_id = ?", String.class, article))
                .isEqualTo("edited");

        mvc.perform(as(adminToken, delete("/weather/delete/" + weather))).andExpect(status().isOk());
        assertThat(count("weather_data", "id", weather)).isZero();

        mvc.perform(json(adminToken, put("/projectTodo/update"), """
                {"id":%d,"title":"t","status":"finished"}""".formatted(todo))).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT status FROM project_todo WHERE id = ?", String.class, todo))
                .isEqualTo("finished");

        // 其余写接口：管理员调用成功（手动抓取和天气刷新会请求外部服务，这里不调）
        jdbc.update("UPDATE news SET update_time = '2026-01-01 00:00:00' WHERE news_id = ?", news);
        mvc.perform(as(adminToken, delete("/news/soft-delete/" + news))).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT update_time > '2026-01-01' FROM news WHERE news_id = ?", Boolean.class, news))
                .isTrue();

        mvc.perform(json(adminToken, post("/rss/source"), """
                {"name":"added","url":"http://example.invalid/added"}""")).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT count(*) FROM rss_sources WHERE name = 'added'", Integer.class)).isOne();
        mvc.perform(json(adminToken, put("/rss/source/" + source), """
                {"name":"renamed","url":"http://example.invalid/rss"}""")).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT name FROM rss_sources WHERE source_id = ?", String.class, source))
                .isEqualTo("renamed");

        mvc.perform(json(adminToken, post("/wxnews/add"), """
                {"title":"added"}""")).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT count(*) FROM rss_articles WHERE title = 'added'", Integer.class)).isOne();
        mvc.perform(as(adminToken, delete("/wxnews/delete/" + article))).andExpect(status().isOk());
        assertThat(count("rss_articles", "article_id", article)).isZero();

        mvc.perform(json(adminToken, post("/weather/add"), """
                {"cityName":"added","cityKey":"added","date":"2026-10-28"}""")).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT count(*) FROM weather_data WHERE city_key = 'added'", Integer.class)).isOne();

        mvc.perform(json(adminToken, post("/projectTodo/create"), """
                {"title":"added"}""")).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT count(*) FROM project_todo WHERE title = 'added'", Integer.class)).isOne();
        mvc.perform(as(adminToken, delete("/projectTodo/delete/" + todo))).andExpect(status().isOk());
        assertThat(count("project_todo", "id", todo)).isZero();
    }

    @Test
    void rssSourceListAndFetchLogsAreAdminOnly() throws Exception {
        // 抓取日志（rss_fetch_logs）包括抓取记录和抓取统计两个接口
        int source = insert("INSERT INTO rss_sources (name, url) VALUES ('s', 'http://example.invalid/rss') "
                + "RETURNING source_id");
        insert("INSERT INTO rss_fetch_logs (source_id, fetch_time, status, error_message) "
                + "VALUES (?, now(), 'FAILED', 'boom') RETURNING log_id", source);

        // 断言带上路径，失败时能看出是哪个接口漏了注解
        for (String path : new String[]{"/rss/sources", "/rss/fetch-records", "/rss/fetch-stats"}) {
            assertThat(mvc.perform(as(aliceToken, get(path))).andReturn().getResponse().getStatus()).as(path)
                    .isEqualTo(403);
            assertThat(mvc.perform(as(adminToken, get(path))).andReturn().getResponse().getStatus()).as(path)
                    .isEqualTo(200);
        }
        mvc.perform(as(adminToken, get("/rss/sources")))
                .andExpect(jsonPath("$[?(@.sourceId == %d)].url".formatted(source)).value("http://example.invalid/rss"));
        mvc.perform(as(adminToken, get("/rss/fetch-records").param("status", "failed")))
                .andExpect(jsonPath("$.records[?(@.sourceId == %d)].errorMessage".formatted(source)).value("boom"));
    }

    @Test
    void usersCanStillQueryWeather() throws Exception {
        // GET /weather/query 会在控制器内部调用 updateWeather 刷新缓存；这是自调用，不经过方法级权限
        jdbc.update("INSERT INTO city_info (city_name, city_key) VALUES ('testcity', 'testkey')");
        ClientHttpRequestFactory original = restTemplate.getRequestFactory();
        MockRestServiceServer server = MockRestServiceServer.bindTo(restTemplate).build();
        try {
            server.expect(requestTo("http://t.weather.sojson.com/api/weather/city/testkey"))
                    .andRespond(withSuccess("""
                            {"cityInfo":{"city":"testcity","citykey":"testkey","parent":"p"},
                             "data":{"pm10":1,"pm25":2,"shidu":"50%","quality":"优","forecast":[
                               {"ymd":"2026-10-28","high":"高温 20℃","low":"低温 10℃","fx":"北风","fl":"2级",
                                "type":"晴","notice":"n","sunrise":"06:30","sunset":"17:30","aqi":30}]}}""",
                            MediaType.APPLICATION_JSON));

            mvc.perform(as(aliceToken, get("/weather/query").param("city", "testcity")))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$[0].weatherType").value("晴"));
            server.verify();
            assertThat(jdbc.queryForObject("SELECT count(*) FROM weather_data WHERE city_key = 'testkey'", Integer.class))
                    .isOne();
        } finally {
            restTemplate.setRequestFactory(original);  // RestTemplate 是单例，别影响同一上下文里的其他测试
        }
    }

    @Test
    void usersManageOnlyTheirOwnTodos() throws Exception {
        // 待办每人各自一份：新建时所有者由服务端决定，请求体里填别人的 user_id 也没用
        mvc.perform(json(aliceToken, post("/projectTodo/create"), """
                {"user_id":%d,"title":"alice-1","status":"waiting"}""".formatted(bob))).andExpect(status().isOk());
        // 前端新增走 PUT /update 不带 id
        mvc.perform(json(aliceToken, put("/projectTodo/update"), """
                {"title":"alice-2","status":"finished"}""")).andExpect(status().isOk());
        assertThat(jdbc.queryForList("SELECT title FROM project_todo WHERE user_id = ? ORDER BY id", String.class, alice))
                .containsExactly("alice-1", "alice-2");
        int aliceTodo = insert("SELECT id FROM project_todo WHERE user_id = ? AND title = 'alice-1'", alice);

        int bobTodo = insert("INSERT INTO project_todo (user_id, title, status) VALUES (?, 'bob', 'waiting') RETURNING id", bob);
        int legacy = insert("INSERT INTO project_todo (title, status) VALUES ('legacy', 'waiting') RETURNING id");

        // 列表只有自己的，看不到别人的和没有所有者的历史待办
        mvc.perform(as(aliceToken, get("/projectTodo/query")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2))
                .andExpect(jsonPath("$[0].title").value("alice-1"));
        mvc.perform(as(aliceToken, get("/projectTodo/pending")))
                .andExpect(jsonPath("$.length()").value(1))
                .andExpect(jsonPath("$[0].title").value("alice-1"));

        // 别人的和历史待办：读、改、删都是 404，数据不变
        for (int other : new int[]{bobTodo, legacy}) {
            mvc.perform(as(aliceToken, get("/projectTodo/" + other))).andExpect(status().isNotFound());
            mvc.perform(json(aliceToken, put("/projectTodo/update"), """
                    {"id":%d,"title":"hacked","status":"finished"}""".formatted(other))).andExpect(status().isNotFound());
            mvc.perform(as(aliceToken, delete("/projectTodo/delete/" + other))).andExpect(status().isNotFound());
        }
        assertThat(jdbc.queryForList("SELECT title FROM project_todo WHERE id IN (?, ?) ORDER BY id", String.class,
                bobTodo, legacy)).containsExactly("bob", "legacy");

        // 自己的：改的时候也不能把待办转给别人
        mvc.perform(json(aliceToken, put("/projectTodo/update"), """
                {"id":%d,"user_id":%d,"title":"alice-1","status":"finished"}""".formatted(aliceTodo, bob)))
                .andExpect(status().isOk());
        assertThat(jdbc.queryForMap("SELECT user_id, status FROM project_todo WHERE id = ?", aliceTodo))
                .containsEntry("user_id", (long) alice).containsEntry("status", "finished");
        mvc.perform(as(aliceToken, get("/projectTodo/" + aliceTodo))).andExpect(status().isOk());
        mvc.perform(as(aliceToken, delete("/projectTodo/delete/" + aliceTodo))).andExpect(status().isOk());
        assertThat(count("project_todo", "id", aliceTodo)).isZero();
    }

    @Test
    void adminsSeeLegacyTodosButNotOtherUsersTodosInTheirList() throws Exception {
        int bobTodo = insert("INSERT INTO project_todo (user_id, title, status) VALUES (?, 'bob', 'waiting') RETURNING id", bob);
        int legacy = insert("INSERT INTO project_todo (title, status) VALUES ('legacy', 'waiting') RETURNING id");

        // 管理员的列表：自己的 + 没有所有者的历史待办，不混入别人的
        mvc.perform(as(adminToken, get("/projectTodo/query")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[*].title", hasItem("legacy")))
                .andExpect(jsonPath("$[*].title", not(hasItem("bob"))));

        // 管理员按 ID 能改、删历史待办和别人的待办（修正数据），所有者不变
        mvc.perform(json(adminToken, put("/projectTodo/update"), """
                {"id":%d,"title":"legacy","status":"finished"}""".formatted(legacy))).andExpect(status().isOk());
        assertThat(jdbc.queryForMap("SELECT user_id, status FROM project_todo WHERE id = ?", legacy))
                .containsEntry("user_id", null).containsEntry("status", "finished");
        mvc.perform(json(adminToken, put("/projectTodo/update"), """
                {"id":%d,"title":"bob","status":"finished"}""".formatted(bobTodo))).andExpect(status().isOk());
        assertThat(jdbc.queryForObject("SELECT user_id FROM project_todo WHERE id = ?", Long.class, bobTodo))
                .isEqualTo((long) bob);
        mvc.perform(as(adminToken, delete("/projectTodo/delete/" + legacy))).andExpect(status().isOk());
        assertThat(count("project_todo", "id", legacy)).isZero();
    }

    @Test
    void chatWindowsAreVisibleToParticipantsOnly() throws Exception {
        int window = jdbc.queryForObject("SELECT coalesce(max(messageWindow), 0) + 1 FROM friend_window_info", Integer.class);
        jdbc.update("INSERT INTO friend_window_info (userId, friendId, messageWindow) VALUES (?, ?, ?), (?, ?, ?)",
                bob, alice, window, alice, bob, window);
        String carolToken = tokenService.issue(data.newUser().getUserId(), "carol", false);
        String message = """
                {"windowId":%d,"sender":"carol","message":"hi","sendTime":"2026-10-28 10:00"}""".formatted(window);

        mvc.perform(as(carolToken, get("/chat/get_window_message/" + window))).andExpect(status().isNotFound());
        mvc.perform(json(carolToken, post("/chat/add_message"), message)).andExpect(status().isNotFound());
        mvc.perform(as(carolToken, get("/chat/get_window_message/not-a-number"))).andExpect(status().isNotFound());

        mvc.perform(json(aliceToken, post("/chat/add_message"), message.replace("carol", "alice"))).andExpect(status().isOk());
        mvc.perform(as(bobToken, get("/chat/get_window_message/" + window)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].message").value("hi"));
    }

    @Test
    void publicProfilesExposeOnlyPublicFields() throws Exception {
        mvc.perform(as(aliceToken, get("/users/" + bob))).andExpect(status().isForbidden());

        mvc.perform(as(aliceToken, get("/profiles/" + bob)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.userId").value(bob))
                .andExpect(jsonPath("$.username").isString())
                .andExpect(jsonPath("$.email").doesNotExist())
                .andExpect(jsonPath("$.password").doesNotExist());
        mvc.perform(as(aliceToken, get("/profiles").param("ids", alice + "," + bob)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2));
        String bobName = jdbc.queryForObject("SELECT username FROM users WHERE user_id = ?", String.class, bob);
        mvc.perform(as(aliceToken, get("/profiles/search").param("username", bobName)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.total").value(1))
                .andExpect(jsonPath("$.records[0].userId").value(bob))
                .andExpect(jsonPath("$.records[0].email").doesNotExist());
        mvc.perform(as(aliceToken, get("/profiles/999999999"))).andExpect(status().isNotFound());
        mvc.perform(get("/profiles/" + bob)).andExpect(status().isUnauthorized());
    }

    @Test
    void newStatsAndStreamEndpointsOnlyServeTheTokenOwner() throws Exception {
        // 两个新接口都不带 userId：没令牌直接 401
        mvc.perform(get("/api/stats/me/trade-daily")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/notifications/stream")).andExpect(status().isUnauthorized());

        // 统计读的是 JWT 里的用户：给 bob 造一行别人的行，alice 看不到
        String uniqueSymbol = "ZZAC01";
        jdbc.update("INSERT INTO user_trade_stat (user_id, stat_date, symbol, placed_count)"
                + " VALUES (?, CURRENT_DATE, ?, 3)"
                + " ON CONFLICT (user_id, stat_date, symbol) DO NOTHING", bob, uniqueSymbol);

        String aliceBody = mvc.perform(as(aliceToken, get("/api/stats/me/trade-daily")))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        assertThat(aliceBody).doesNotContain(uniqueSymbol);

        mvc.perform(as(bobToken, get("/api/stats/me/trade-daily")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[?(@.symbol == '" + uniqueSymbol + "')].placedCount").value(hasItem(3)));
    }
}
