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
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 新闻进 RAG 的内部只读接口（P2 T7）：GET /internal/agent/v1/news/recent?limit=。
 * 数据源是 rss_articles（有 RSS 写入方），只返回标题非空的条目，摘要截断到 300 字。
 */
class AgentNewsIT extends IntegrationTest {

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Value("${app.agent.service-token}") String serviceToken;

    MockMvc mvc;
    String userToken;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        int userId = data.newUser().getUserId();
        userToken = data.delegate(tokenService.issue(userId, "alice", false));
    }

    private ResultActions call(String path) throws Exception {
        return mvc.perform(get(AgentApi.PREFIX + path)
                .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                .header("Authorization", "Bearer " + userToken));
    }

    private int article(String title, String description, String link, String publishDate) {
        return jdbc.queryForObject(
                "INSERT INTO rss_articles (title, description, link, publish_date, fetch_date) "
                        + "VALUES (?, ?, ?, ?::timestamp, '2026-11-01 08:00') RETURNING article_id",
                Integer.class, title, description, link, publishDate);
    }

    @Test
    void emptyTableReturnsEmptyArray() throws Exception {
        call("/news/recent")
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_JSON))
                .andExpect(jsonPath("$.items", hasSize(0)));
    }

    @Test
    void newestFirstWithPublishDateNullLastAndArticleIdAsTieBreaker() throws Exception {
        int old = article("旧闻", "摘要", "https://example.com/old", "2026-10-20 09:00");
        int newer = article("较新", "摘要", "https://example.com/newer", "2026-10-31 18:00");
        int alsoNewer = article("同一天更晚发布", "摘要", "https://example.com/newest", "2026-10-31 18:00");
        int noDate = article("没有发布时间", "摘要", "https://example.com/nodate", null);

        call("/news/recent")
                .andExpect(jsonPath("$.items[*].articleId",
                        contains(alsoNewer, newer, old, noDate)))
                .andExpect(jsonPath("$.items[0].title").value("同一天更晚发布"))
                .andExpect(jsonPath("$.items[0].summary").value("摘要"))
                .andExpect(jsonPath("$.items[0].link").value("https://example.com/newest"))
                .andExpect(jsonPath("$.items[0].publishedAt").value("2026-10-31T18:00:00"))
                .andExpect(jsonPath("$.items[3].publishedAt").value(nullValue()));
    }

    @Test
    void summaryIsTruncatedToThreeHundredCharsAndMissingDescriptionIsNull() throws Exception {
        String longDescription = "白酒".repeat(400);
        article("长摘要", longDescription, "https://example.com/long", "2026-10-30 10:00");
        article("没有摘要", null, "https://example.com/none", "2026-10-29 10:00");

        call("/news/recent")
                .andExpect(jsonPath("$.items[0].summary").value(longDescription.substring(0, 300)))
                .andExpect(jsonPath("$.items[1].summary").value(nullValue()));
    }

    @Test
    void entriesWithoutTitleAreSkipped() throws Exception {
        article("有标题", "摘要", "https://example.com/kept", "2026-10-30 10:00");
        article(null, "没有标题", "https://example.com/null", "2026-10-31 10:00");
        article("", "空标题", "https://example.com/blank", "2026-10-31 11:00");

        call("/news/recent")
                .andExpect(jsonPath("$.items", hasSize(1)))
                .andExpect(jsonPath("$.items[0].title").value("有标题"));
    }

    @Test
    void whitespaceOnlyTitlesAreSkipped() throws Exception {
        // 真实 RSS 里可能抓到只有空格的标题：trim 后为空，同样不能入库（DeepSeek 审阅）
        article("正常标题", "摘要", "https://example.com/kept", "2026-10-30 10:00");
        article("   ", "全空格标题", "https://example.com/spaces", "2026-10-31 10:00");
        article("     ", "多个空格标题", "https://example.com/mixed", "2026-10-31 11:00");

        call("/news/recent")
                .andExpect(jsonPath("$.items", hasSize(1)))
                .andExpect(jsonPath("$.items[0].title").value("正常标题"));
    }

    @Test
    void linkOnlyAllowsHttpAndHttpsSchemes() throws Exception {
        article("正常 https", "摘要", "https://example.com/a", "2026-10-30 10:00");
        article("大写 HTTPS", "摘要", "HTTPS://EXAMPLE.COM/B", "2026-10-29 10:00");
        article("http 带首尾空格", "摘要", "  http://example.com/c  ", "2026-10-28 10:00");
        article("javascript", "摘要", "javascript:alert(1)", "2026-10-27 10:00");
        article("data", "摘要", "data:text/html,<script>alert(1)</script>", "2026-10-26 10:00");
        article("空链接", "摘要", "", "2026-10-25 10:00");
        article("null 链接", "摘要", null, "2026-10-24 10:00");

        // link 是外部数据：只放行 http/https（大小写不敏感、先在 Java 侧 trim），其余一律 null。
        // 逐条断言（jsonPath 的 [*] 展开会跳过 null，用不了 contains）
        call("/news/recent")
                .andExpect(jsonPath("$.items[0].link").value("https://example.com/a"))
                .andExpect(jsonPath("$.items[1].link").value("HTTPS://EXAMPLE.COM/B"))
                .andExpect(jsonPath("$.items[2].link").value("http://example.com/c"))
                .andExpect(jsonPath("$.items[3].link").value(nullValue()))
                .andExpect(jsonPath("$.items[4].link").value(nullValue()))
                .andExpect(jsonPath("$.items[5].link").value(nullValue()))
                .andExpect(jsonPath("$.items[6].link").value(nullValue()));
    }

    @Test
    void limitDefaultsToTwenty() throws Exception {
        for (int i = 1; i <= 25; i++) {
            article("新闻 " + i, "摘要", "https://example.com/" + i, "2026-10-30 10:" + String.format("%02d", i));
        }
        call("/news/recent").andExpect(jsonPath("$.items", hasSize(20)));
        call("/news/recent?limit=3").andExpect(jsonPath("$.items", hasSize(3)));
        call("/news/recent?limit=100").andExpect(jsonPath("$.items", hasSize(25)));
    }

    @Test
    void limitOutsideOneToHundredIsBadRequest() throws Exception {
        for (String limit : new String[]{"0", "-1", "101", "999"}) {
            call("/news/recent?limit=" + limit)
                    .andExpect(status().isBadRequest())
                    .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                    .andExpect(jsonPath("$.code").value("invalid_argument"));
        }
        call("/news/recent?limit=abc")
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("invalid_argument"));
    }

    @Test
    void missingServiceTokenOrUserJwtIsUnauthorized() throws Exception {
        mvc.perform(get(AgentApi.PREFIX + "/news/recent")
                        .header("Authorization", "Bearer " + userToken))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("service_unauthorized"));
        mvc.perform(get(AgentApi.PREFIX + "/news/recent")
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("unauthenticated"));
    }
}
