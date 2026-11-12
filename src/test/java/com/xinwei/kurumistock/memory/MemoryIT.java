package com.xinwei.kurumistock.memory;

import com.xinwei.kurumistock.agent.AgentApi;
import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.util.List;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 长期记忆（P3 T2）：Agent 内部读写接口和前端管理接口。alice 是当前用户，bob 是另一个用户，
 * 跨用户的读、改、删一律当作不存在处理，并确认 bob 的数据没变。
 */
class MemoryIT extends IntegrationTest {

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

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        alice = data.newUser().getUserId();
        bob = data.newUser().getUserId();
        aliceToken = tokenService.issue(alice, "alice", false);
        bobToken = tokenService.issue(bob, "bob", false);
    }

    // ---- 请求工具 ----

    private MockHttpServletRequestBuilder internal(MockHttpServletRequestBuilder request, String token) {
        return request.header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                .header("Authorization", "Bearer " + data.delegate(token));
    }

    private ResultActions write(String token, String key, String body) throws Exception {
        var request = internal(post(AgentApi.PREFIX + "/memories"), token)
                .contentType(MediaType.APPLICATION_JSON).content(body);
        if (key != null) {
            request.header("Idempotency-Key", key);
        }
        return mvc.perform(request);
    }

    private ResultActions snapshot(String token) throws Exception {
        return mvc.perform(internal(get(AgentApi.PREFIX + "/memories"), token));
    }

    private ResultActions api(String token, MockHttpServletRequestBuilder request) throws Exception {
        return mvc.perform(request.header("Authorization", "Bearer " + token));
    }

    private void acknowledge(String token) throws Exception {
        api(token, post("/api/v1/memories/notice")).andExpect(status().isOk());
    }

    private static String fact(String content) {
        return "{\"kind\":\"fact\",\"content\":\"%s\",\"source\":\"inferred\"}".formatted(content);
    }

    private static String profile(String key, String content, String source) {
        return "{\"kind\":\"profile\",\"profileKey\":\"%s\",\"content\":\"%s\",\"source\":\"%s\"}"
                .formatted(key, content, source);
    }

    private static String body(List<String> upserts, List<Long> deletes) {
        return "{\"upserts\":[%s],\"deletes\":[%s],\"conversationId\":\"c1\"}".formatted(
                String.join(",", upserts), deletes.stream().map(String::valueOf).collect(Collectors.joining(",")));
    }

    private long id(int userId, String content) {
        return jdbc.queryForObject("SELECT memory_id FROM user_memory WHERE user_id = ? AND content = ?",
                Long.class, userId, content);
    }

    private List<String> contents(int userId) {
        return jdbc.queryForList("SELECT content FROM user_memory WHERE user_id = ? ORDER BY memory_id",
                String.class, userId);
    }

    // ---- 开关：先告知、后保存（D4）----

    @Test
    void writesAreRejectedUntilNoticeIsAcknowledgedAndWhenDisabled() throws Exception {
        String request = body(List.of(fact("用户是程序员")), List.of());
        snapshot(aliceToken).andExpect(status().isOk())
                .andExpect(jsonPath("$.enabled").value(true))
                .andExpect(jsonPath("$.noticeAcknowledged").value(false))
                .andExpect(jsonPath("$.items", hasSize(0)));
        write(aliceToken, "k1", request).andExpect(status().isConflict())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("memory_disabled"));
        assertThat(contents(alice)).isEmpty();

        acknowledge(aliceToken);
        // 被拒绝的那次没有占住幂等键：同一个键现在可以正常写入
        write(aliceToken, "k1", request).andExpect(status().isOk())
                .andExpect(jsonPath("$.written[0].content").value("用户是程序员"));
        snapshot(aliceToken).andExpect(jsonPath("$.noticeAcknowledged").value(true))
                .andExpect(jsonPath("$.items[0].content").value("用户是程序员"));

        // 关闭后：Agent 读不到内容（不注入），也写不进去；已有记忆保留
        api(aliceToken, put("/api/v1/memories/settings").contentType(MediaType.APPLICATION_JSON)
                .content("{\"enabled\":false}")).andExpect(status().isOk())
                .andExpect(jsonPath("$.enabled").value(false));
        snapshot(aliceToken).andExpect(jsonPath("$.enabled").value(false)).andExpect(jsonPath("$.items", hasSize(0)));
        write(aliceToken, "k2", body(List.of(fact("用户在学Python")), List.of()))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("memory_disabled"));
        assertThat(contents(alice)).containsExactly("用户是程序员");
    }

    @Test
    void disablingWithDeleteAllRemovesEverythingAndNoticeKeepsFirstTime() throws Exception {
        acknowledge(aliceToken);
        var first = jdbc.queryForObject("SELECT notice_acknowledged_at FROM user_memory_settings WHERE user_id = ?",
                java.sql.Timestamp.class, alice);
        acknowledge(aliceToken);
        assertThat(jdbc.queryForObject("SELECT notice_acknowledged_at FROM user_memory_settings WHERE user_id = ?",
                java.sql.Timestamp.class, alice)).isEqualTo(first);

        write(aliceToken, "k1", body(List.of(fact("用户是程序员"), profile("risk_preference", "保守", "inferred")),
                List.of())).andExpect(status().isOk());
        api(aliceToken, put("/api/v1/memories/settings").contentType(MediaType.APPLICATION_JSON)
                .content("{\"enabled\":true,\"deleteAll\":true}")).andExpect(status().isBadRequest());
        assertThat(contents(alice)).hasSize(2);
        api(aliceToken, put("/api/v1/memories/settings").contentType(MediaType.APPLICATION_JSON)
                .content("{\"enabled\":false,\"deleteAll\":true}")).andExpect(status().isOk());
        assertThat(contents(alice)).isEmpty();
        api(aliceToken, get("/api/v1/memories/settings")).andExpect(jsonPath("$.enabled").value(false))
                .andExpect(jsonPath("$.noticeAcknowledgedAt").isNotEmpty());
    }

    // ---- 写入规则（§4.2、D5）----

    @Test
    void profileOverwritesFactsDeduplicateAndUpdatesMergeByContent() throws Exception {
        acknowledge(aliceToken);
        write(aliceToken, "k1", body(List.of(profile("risk_preference", "保守", "inferred"), fact("用户喜欢 ESG。"),
                fact("用户是程序员")), List.of())).andExpect(status().isOk())
                .andExpect(jsonPath("$.written", hasSize(3)));
        long esg = id(alice, "用户喜欢 ESG。");
        long coder = id(alice, "用户是程序员");

        // 画像新值覆盖旧值；规范化后相同的事实（空白、标点、大小写）不新增，来源保留更强的 user_explicit
        write(aliceToken, "k2", body(List.of(profile("risk_preference", "激进", "user_explicit"),
                "{\"kind\":\"fact\",\"content\":\"用户喜欢esg\",\"source\":\"user_explicit\"}"), List.of()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.written[1].id").value(esg));
        write(aliceToken, "k3", body(List.of(fact("用户喜欢ESG")), List.of())).andExpect(status().isOk());
        assertThat(jdbc.queryForList("SELECT content FROM user_memory WHERE user_id = ? AND kind = 'profile'",
                String.class, alice)).containsExactly("激进");
        assertThat(jdbc.queryForObject("SELECT source FROM user_memory WHERE memory_id = ?", String.class, esg))
                .isEqualTo("user_explicit");
        assertThat(contents(alice)).hasSize(3);

        // 改写一条事实；改成和另一条一样的内容时合并成那一条
        write(aliceToken, "k4", body(List.of(
                "{\"kind\":\"fact\",\"content\":\"用户是后端程序员\",\"source\":\"inferred\",\"id\":%d}".formatted(coder)),
                List.of())).andExpect(status().isOk()).andExpect(jsonPath("$.written[0].id").value(coder));
        write(aliceToken, "k5", body(List.of(
                "{\"kind\":\"fact\",\"content\":\"用户喜欢 ESG\",\"source\":\"inferred\",\"id\":%d}".formatted(coder)),
                List.of())).andExpect(status().isOk())
                .andExpect(jsonPath("$.deleted", contains((int) coder)))
                .andExpect(jsonPath("$.written[0].id").value(esg));
        assertThat(contents(alice)).containsExactly("激进", "用户喜欢 ESG。");
    }

    @Test
    void upsertsKeepWorkingAfterStatementsArePrepared() throws Exception {
        // pgjdbc 同一条语句执行 5 次后改用服务端预编译；部分唯一索引的 ON CONFLICT 之后也要照常工作
        acknowledge(aliceToken);
        for (int i = 0; i < 12; i++) {
            write(aliceToken, "loop-" + i, body(List.of(profile("answer_style", "风格" + i, "inferred"),
                    fact("重复的事实")), List.of())).andExpect(status().isOk());
        }
        assertThat(contents(alice)).containsExactly("风格11", "重复的事实");
    }

    @Test
    void factsBeyondTheLimitEvictTheLeastRecentlyUpdated() throws Exception {
        acknowledge(aliceToken);
        for (int i = 0; i < MemoryService.MAX_FACTS; i++) {
            jdbc.update("INSERT INTO user_memory (user_id, kind, content, source, content_hash, updated_at) "
                            + "VALUES (?, 'fact', ?, 'inferred', ?, now() - make_interval(days => ?))",
                    alice, "事实" + i, MemoryService.contentHash("事实" + i), MemoryService.MAX_FACTS - i);
        }
        long oldest = id(alice, "事实0");
        long second = id(alice, "事实1");
        write(aliceToken, "k1", body(List.of(fact("新事实甲"), fact("新事实乙"), profile("experience", "新手", "inferred")),
                List.of())).andExpect(status().isOk())
                .andExpect(jsonPath("$.evicted", contains((int) oldest, (int) second)))
                .andExpect(jsonPath("$.written", hasSize(3)));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_memory WHERE user_id = ? AND kind = 'fact'",
                Integer.class, alice)).isEqualTo(MemoryService.MAX_FACTS);
        // 画像不占事实的上限
        assertThat(contents(alice)).contains("新事实甲", "新事实乙", "新手").doesNotContain("事实0", "事实1");
    }

    @Test
    void writesCannotTouchAnotherUsersMemories() throws Exception {
        acknowledge(aliceToken);
        acknowledge(bobToken);
        write(bobToken, "k1", body(List.of(fact("bob 的事实"), profile("answer_style", "简短", "inferred")), List.of()))
                .andExpect(status().isOk());
        long bobFact = id(bob, "bob 的事实");
        long bobProfile = id(bob, "简短");

        // alice 拿着 bob 的 ID 删除、改写：不报错也不生效，列在 ignored 里
        write(aliceToken, "k1", body(List.of(
                "{\"kind\":\"fact\",\"content\":\"改掉\",\"source\":\"inferred\",\"id\":%d}".formatted(bobFact)),
                List.of(bobFact, bobProfile))).andExpect(status().isOk())
                .andExpect(jsonPath("$.ignored", contains((int) bobFact, (int) bobProfile)))
                .andExpect(jsonPath("$.deleted", hasSize(0)))
                .andExpect(jsonPath("$.written", hasSize(0)));
        assertThat(contents(bob)).containsExactly("bob 的事实", "简短");
        snapshot(aliceToken).andExpect(jsonPath("$.items", hasSize(0)));
        // 请求体里塞 userId 也选不了别人：多余字段被忽略，身份只看 JWT
        write(aliceToken, "k2", "{\"userId\":%d,\"upserts\":[%s],\"deletes\":[]}".formatted(bob, fact("alice 的事实")))
                .andExpect(status().isOk());
        assertThat(contents(alice)).containsExactly("alice 的事实");
        assertThat(contents(bob)).containsExactly("bob 的事实", "简短");
    }

    // ---- 幂等（ADR 0003）----

    @Test
    void sameKeyReplaysTheFirstResponseAndDifferentBodyIsRejected() throws Exception {
        acknowledge(aliceToken);
        acknowledge(bobToken);
        String request = body(List.of(fact("用户是程序员")), List.of());
        String first = write(aliceToken, "turn-1", request).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        long coder = id(alice, "用户是程序员");

        assertThat(write(aliceToken, "turn-1", request).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString()).isEqualTo(first);

        // 用户在两次之间删掉了这条：重放不会把它写回来，written 里也不再有它
        api(aliceToken, delete("/api/v1/memories/" + coder)).andExpect(status().isNoContent());
        write(aliceToken, "turn-1", request).andExpect(status().isOk())
                .andExpect(jsonPath("$.written", hasSize(0)));
        assertThat(contents(alice)).isEmpty();
        // 键表里没有记忆正文
        assertThat(jdbc.queryForObject("SELECT response FROM memory_write_key WHERE user_id = ?", String.class, alice))
                .doesNotContain("程序员").contains(String.valueOf(coder));

        write(aliceToken, "turn-1", body(List.of(fact("别的内容")), List.of()))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("idempotency_key_reused"));
        // 键按人隔离：bob 用同一个键是另一次写入
        write(bobToken, "turn-1", request).andExpect(status().isOk());
        assertThat(contents(bob)).containsExactly("用户是程序员");
    }

    @Test
    void expiredKeysArePurged() throws Exception {
        acknowledge(aliceToken);
        String request = body(List.of(fact("用户是程序员")), List.of());
        write(aliceToken, "old", request).andExpect(status().isOk());
        jdbc.update("UPDATE memory_write_key SET created_at = now() - interval '25 hours' WHERE user_id = ?", alice);
        write(aliceToken, "new", body(List.of(), List.of())).andExpect(status().isOk());
        assertThat(jdbc.queryForList("SELECT idempotency_key FROM memory_write_key WHERE user_id = ?",
                String.class, alice)).containsExactly("new");
    }

    // ---- 参数校验 ----

    @Test
    void invalidWritesAreRejectedWithProblemDetails() throws Exception {
        acknowledge(aliceToken);
        String ok = body(List.of(fact("用户是程序员")), List.of());
        write(aliceToken, null, ok).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("invalid_argument"));
        write(aliceToken, "bad key!", ok).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("invalid_argument"));
        String tooLong = IntStream.range(0, 101).mapToObj(i -> "长").collect(Collectors.joining());
        for (String upsert : List.of(fact(tooLong), fact("！！。"), fact(" "),
                "{\"kind\":\"memo\",\"content\":\"x\",\"source\":\"inferred\"}",
                "{\"kind\":\"profile\",\"content\":\"保守\",\"source\":\"inferred\"}",
                "{\"kind\":\"fact\",\"profileKey\":\"experience\",\"content\":\"x\",\"source\":\"inferred\"}",
                "{\"kind\":\"profile\",\"profileKey\":\"height\",\"content\":\"x\",\"source\":\"inferred\"}",
                "{\"kind\":\"profile\",\"profileKey\":\"experience\",\"content\":\"x\",\"source\":\"inferred\",\"id\":1}",
                "{\"kind\":\"fact\",\"content\":\"x\",\"source\":\"system\"}")) {
            write(aliceToken, "k-" + upsert.hashCode(), body(List.of(upsert), List.of()))
                    .andExpect(status().isBadRequest())
                    .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                    .andExpect(jsonPath("$.code").value("invalid_argument"));
        }
        write(aliceToken, "k-json", "{not json").andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("invalid_argument"));
        assertThat(contents(alice)).isEmpty();
    }

    // ---- 前端接口 ----

    @Test
    void usersOnlySeeAndDeleteTheirOwnMemories() throws Exception {
        acknowledge(aliceToken);
        acknowledge(bobToken);
        write(aliceToken, "k1", body(List.of(fact("alice 甲"), profile("experience", "新手", "inferred")), List.of()))
                .andExpect(status().isOk());
        write(bobToken, "k1", body(List.of(fact("bob 甲")), List.of())).andExpect(status().isOk());
        long bobFact = id(bob, "bob 甲");

        api(aliceToken, get("/api/v1/memories")).andExpect(status().isOk())
                .andExpect(jsonPath("$.items[*].content", contains("新手", "alice 甲")))
                .andExpect(jsonPath("$.items[0].kind").value("profile"))
                .andExpect(jsonPath("$.items[0].profileKey").value("experience"));
        api(aliceToken, delete("/api/v1/memories/" + bobFact)).andExpect(status().isNotFound());
        api(aliceToken, delete("/api/v1/memories")).andExpect(status().isNoContent());
        assertThat(contents(alice)).isEmpty();
        assertThat(contents(bob)).containsExactly("bob 甲");
        // 管理员也只看得到自己的
        String adminToken = tokenService.issue(data.newUser().getUserId(), "admin", true);
        api(adminToken, get("/api/v1/memories")).andExpect(jsonPath("$.items", hasSize(0)));
        api(adminToken, delete("/api/v1/memories/" + bobFact)).andExpect(status().isNotFound());
        assertThat(contents(bob)).containsExactly("bob 甲");
    }

    @Test
    void updatedSinceReturnsOnlyRecentChanges() throws Exception {
        acknowledge(aliceToken);
        write(aliceToken, "k1", body(List.of(fact("旧的"), fact("边界"), fact("新的")), List.of()))
                .andExpect(status().isOk());
        // 用相对时间，不依赖运行测试时的日期；恰好等于 updatedSince 的也要返回（含边界）
        jdbc.update("UPDATE user_memory SET updated_at = now() - interval '30 days' WHERE user_id = ? AND content = '旧的'", alice);
        jdbc.update("UPDATE user_memory SET updated_at = date_trunc('second', now() - interval '1 day') "
                + "WHERE user_id = ? AND content = '边界'", alice);
        String since = jdbc.queryForObject("SELECT to_char(updated_at, 'YYYY-MM-DD\"T\"HH24:MI:SS') FROM user_memory "
                + "WHERE user_id = ? AND content = '边界'", String.class, alice);
        api(aliceToken, get("/api/v1/memories").param("updatedSince", since))
                .andExpect(jsonPath("$.items[*].content", contains("新的", "边界")));
        api(aliceToken, get("/api/v1/memories").param("updatedSince", "昨天")).andExpect(status().isBadRequest());
        // serverTime 是数据库时钟：拿它当 updatedSince，能查到同一时刻及之后写入的内容
        String serverTime = com.jayway.jsonpath.JsonPath.read(api(aliceToken, get("/api/v1/memories"))
                .andReturn().getResponse().getContentAsString(), "$.serverTime");
        api(aliceToken, get("/api/v1/memories").param("updatedSince", serverTime))
                .andExpect(jsonPath("$.items[*].content", contains("新的")));
    }

    @Test
    void memoriesAreDeletedWithTheUser() throws Exception {
        acknowledge(aliceToken);
        write(aliceToken, "k1", body(List.of(fact("用户是程序员")), List.of())).andExpect(status().isOk());
        jdbc.update("DELETE FROM users WHERE user_id = ?", alice);
        for (String table : List.of("user_memory", "user_memory_settings", "memory_write_key")) {
            assertThat(jdbc.queryForObject("SELECT count(*) FROM " + table + " WHERE user_id = ?", Integer.class, alice))
                    .as(table).isZero();
        }
    }
}
