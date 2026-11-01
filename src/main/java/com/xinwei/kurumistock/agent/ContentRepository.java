package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.ForumPost;
import com.xinwei.kurumistock.agent.AgentModels.NewsFeedItem;
import com.xinwei.kurumistock.agent.AgentModels.NewsItem;
import org.jooq.Condition;
import org.jooq.DSLContext;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Locale;

import static com.xinwei.kurumistock.jooq.Tables.FORUM_POSTS;
import static com.xinwei.kurumistock.jooq.Tables.NEWS;
import static com.xinwei.kurumistock.jooq.Tables.RSS_ARTICLES;
import static org.jooq.impl.DSL.coalesce;
import static org.jooq.impl.DSL.noCondition;
import static org.jooq.impl.DSL.substring;
import static org.jooq.impl.DSL.trim;

/** 新闻和论坛的关键词检索（P2 起新闻改为 RAG 检索）；新闻 RAG 的数据源是 rss_articles（P2 T7）。 */
@Repository
public class ContentRepository {

    static final int EXCERPT_LENGTH = 300;

    private final DSLContext dsl;

    public ContentRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    /**
     * 最新的 RSS 新闻（P2 T7 新闻进 RAG 的数据源）：按发布时间倒序，发布时间相同按 article_id 倒序。
     * 只返回标题非空的条目（空白串也算空，用 trim 比较）；摘要截断到 {@link #EXCERPT_LENGTH} 字，
     * description 为空时 summary 为 null。link 只放行 http/https，见 {@link #safeLink(String)}。
     */
    public List<NewsFeedItem> recentNews(int limit) {
        var a = RSS_ARTICLES;
        return dsl.select(a.ARTICLE_ID, a.TITLE, substring(a.DESCRIPTION, 1, EXCERPT_LENGTH),
                        a.LINK, a.PUBLISH_DATE)
                .from(a)
                .where(a.TITLE.isNotNull().and(trim(a.TITLE).ne("")))
                .orderBy(a.PUBLISH_DATE.desc().nullsLast(), a.ARTICLE_ID.desc())
                .limit(limit)
                .fetch(r -> new NewsFeedItem(r.value1(), r.value2(), r.value3(), safeLink(r.value4()),
                        r.value5()));
    }

    /**
     * RSS 的 link 是外部数据：只放行 trim 后以 http:// 或 https:// 开头（大小写不敏感）的链接，
     * 其他（javascript:、data:、相对路径、空串等）一律返回 null，避免把不可信 scheme 交给 Agent/前端。
     */
    static String safeLink(String link) {
        if (link == null) {
            return null;
        }
        String trimmed = link.trim();
        String lower = trimmed.toLowerCase(Locale.ROOT);
        return lower.startsWith("http://") || lower.startsWith("https://") ? trimmed : null;
    }

    /** q 为空时返回最新的新闻。 */
    public List<NewsItem> searchNews(String q, int limit) {
        Condition matches = q == null ? noCondition()
                : NEWS.TITLE.containsIgnoreCase(q).or(NEWS.CONTENT.containsIgnoreCase(q));
        return dsl.select(NEWS.NEWS_ID, NEWS.TITLE, substring(NEWS.CONTENT, 1, EXCERPT_LENGTH),
                        NEWS.SOURCE, NEWS.CATEGORY, NEWS.CREATE_TIME)
                .from(NEWS)
                .where(matches)
                .orderBy(NEWS.CREATE_TIME.desc().nullsLast(), NEWS.NEWS_ID.desc())
                .limit(limit)
                .fetch(r -> new NewsItem(r.value1(), r.value2(), r.value3(), r.value4(), r.value5(), r.value6()));
    }

    /** 只检索正常状态的帖子；q 为空时返回最新的帖子。 */
    public List<ForumPost> searchForum(String q, int limit) {
        var f = FORUM_POSTS;
        Condition matches = q == null ? noCondition()
                : f.TITLE.containsIgnoreCase(q).or(f.CONTENT.containsIgnoreCase(q));
        return dsl.select(f.POST_ID, f.TITLE, substring(f.CONTENT, 1, EXCERPT_LENGTH), f.CATEGORY,
                        coalesce(f.LIKE_COUNT, 0), coalesce(f.COMMENT_COUNT, 0), f.CREATE_TIME)
                .from(f)
                .where(coalesce(f.STATUS, "normal").eq("normal"))
                .and(matches)
                .orderBy(f.CREATE_TIME.desc().nullsLast(), f.POST_ID.desc())
                .limit(limit)
                .fetch(r -> new ForumPost(r.value1(), r.value2(), r.value3(), r.value4(),
                        r.value5(), r.value6(), r.value7()));
    }
}
