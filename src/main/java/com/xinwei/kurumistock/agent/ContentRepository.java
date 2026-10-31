package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.ForumPost;
import com.xinwei.kurumistock.agent.AgentModels.NewsItem;
import org.jooq.Condition;
import org.jooq.DSLContext;
import org.springframework.stereotype.Repository;

import java.util.List;

import static com.xinwei.kurumistock.jooq.Tables.FORUM_POSTS;
import static com.xinwei.kurumistock.jooq.Tables.NEWS;
import static org.jooq.impl.DSL.coalesce;
import static org.jooq.impl.DSL.noCondition;
import static org.jooq.impl.DSL.substring;

/** 新闻和论坛的关键词检索（P2 起新闻改为 RAG 检索）。只返回正文开头一段，不返回全文。 */
@Repository
public class ContentRepository {

    static final int EXCERPT_LENGTH = 300;

    private final DSLContext dsl;

    public ContentRepository(DSLContext dsl) {
        this.dsl = dsl;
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
