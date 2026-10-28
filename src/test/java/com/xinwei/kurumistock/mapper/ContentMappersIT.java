package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.xinwei.kurumistock.model.*;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import java.math.BigDecimal;
import java.time.LocalDateTime;

import static org.assertj.core.api.Assertions.assertThat;

class ContentMappersIT extends IntegrationTest {

    @Autowired TestData data;
    @Autowired ArticleMapper articleMapper;
    @Autowired FeedbackMapper feedbackMapper;
    @Autowired NewsMapper newsMapper;
    @Autowired ForumPostMapper forumPostMapper;
    @Autowired ForumCommentMapper forumCommentMapper;
    @Autowired PostLikeMapper postLikeMapper;
    @Autowired CommentLikeMapper commentLikeMapper;
    @Autowired RssSourcesMapper rssSourcesMapper;
    @Autowired RssArticlesMapper rssArticlesMapper;
    @Autowired RssFetchLogsMapper rssFetchLogsMapper;
    @Autowired WxNewsMapper wxNewsMapper;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
    }

    @Test
    void articles() {
        Article article = new Article(null, userId, "标题", "正文", null, null, "draft");
        assertThat(articleMapper.insertArticle(article)).isEqualTo(1);
        assertThat(article.getArticleId()).isNotNull();

        article.setStatus("published");
        assertThat(articleMapper.updateArticle(article.getArticleId(), -1, article)).isZero();
        assertThat(articleMapper.updateArticle(article.getArticleId(), userId, article)).isEqualTo(1);
        assertThat(articleMapper.findById(article.getArticleId()).getStatus()).isEqualTo("published");

        Article deleted = new Article(null, userId, "已删除", "x", null, null, "deleted");
        articleMapper.insertArticle(deleted);
        assertThat(articleMapper.findByUserId(userId)).extracting(Article::getArticleId)
                .containsExactly(article.getArticleId());

        assertThat(articleMapper.deleteArticle(article.getArticleId(), -1)).isZero();
        assertThat(articleMapper.deleteArticle(article.getArticleId(), userId)).isEqualTo(1);
    }

    @Test
    void feedback() {
        Feedback feedback = new Feedback();
        feedback.setUserId(userId);
        feedback.setType("complaint");
        feedback.setContent("投诉内容");
        feedback.setCreateTime(LocalDateTime.now());
        assertThat(feedbackMapper.save(feedback)).isEqualTo(1);
        assertThat(feedback.getFeedbackId()).isPositive();

        assertThat(feedbackMapper.findByUserId(userId)).hasSize(1);
        assertThat(feedbackMapper.findAll()).extracting(Feedback::getFeedbackId).contains(feedback.getFeedbackId());

        assertThat(feedbackMapper.findById(feedback.getFeedbackId()).getUserId()).isEqualTo(userId);
        feedback.setType("survey");
        assertThat(feedbackMapper.update(feedback)).isEqualTo(1);
        assertThat(feedbackMapper.findByUserId(userId).get(0).getType()).isEqualTo("survey");
        assertThat(feedbackMapper.delete(feedback.getFeedbackId(), -1)).isZero();
        assertThat(feedbackMapper.delete(feedback.getFeedbackId(), userId)).isEqualTo(1);
    }

    @Test
    void news() {
        News news = new News();
        news.setTitle("测试新闻");
        news.setCategory("测试");
        news.setReadCount(3);
        news.setRecommendScore(new BigDecimal("0.5"));
        assertThat(newsMapper.insert(news)).isEqualTo(1);
        assertThat(news.getNewsId()).isNotNull();
        assertThat(newsMapper.selectList(new QueryWrapper<News>().eq("category", "测试"))).hasSize(1);
    }

    @Test
    void forum() {
        ForumPost post = new ForumPost();
        post.setUserId(userId);
        post.setTitle("帖子");
        post.setContent("内容");
        post.setViewCount(0);
        post.setLikeCount(0);
        post.setCommentCount(0);
        post.setCreateTime(LocalDateTime.now());
        assertThat(forumPostMapper.insert(post)).isEqualTo(1);

        ForumComment comment = new ForumComment();
        comment.setPostId(post.getPostId());
        comment.setUserId(userId);
        comment.setContent("评论");
        comment.setLikeCount(0);
        comment.setCreateTime(LocalDateTime.now());
        assertThat(forumCommentMapper.insert(comment)).isEqualTo(1);

        PostLike postLike = new PostLike();
        postLike.setPostId(post.getPostId());
        postLike.setUserId(userId);
        postLike.setCreateTime(LocalDateTime.now());
        assertThat(postLikeMapper.insert(postLike)).isEqualTo(1);

        CommentLike commentLike = new CommentLike();
        commentLike.setCommentId(comment.getCommentId());
        commentLike.setUserId(userId);
        assertThat(commentLikeMapper.insert(commentLike)).isEqualTo(1);

        assertThat(forumCommentMapper.selectList(new QueryWrapper<ForumComment>().eq("post_id", post.getPostId()))).hasSize(1);
    }

    @Test
    void rss() {
        RssSources source = new RssSources();
        source.setName("测试源");
        source.setUrl("https://example.com/rss.xml");
        source.setIsActive(true);
        source.setErrorCount(0);
        assertThat(rssSourcesMapper.insert(source)).isEqualTo(1);
        assertThat(rssSourcesMapper.selectActiveSources()).extracting(RssSources::getSourceId).contains(source.getSourceId());

        source.setErrorCount(2);
        source.setLastFetchTime(LocalDateTime.now());
        assertThat(rssSourcesMapper.updateSourceFetchStatus(source)).isEqualTo(1);
        assertThat(rssSourcesMapper.selectById(source.getSourceId()).getErrorCount()).isEqualTo(2);

        RssArticles article = new RssArticles();
        article.setSourceId(source.getSourceId());
        article.setTitle("文章");
        article.setLink("https://example.com/a");
        article.setIsImportant(false);
        assertThat(rssArticlesMapper.insert(article)).isEqualTo(1);
        assertThat(rssArticlesMapper.selectOne(new QueryWrapper<RssArticles>().eq("link", "https://example.com/a"))).isNotNull();

        RssFetchLogs log = new RssFetchLogs();
        log.setSourceId(source.getSourceId());
        log.setFetchTime(LocalDateTime.now());
        log.setStatus("success");
        log.setArticlesFetched(1);
        assertThat(rssFetchLogsMapper.insert(log)).isEqualTo(1);
    }

    @Test
    void wxNews() {
        WxNews news = new WxNews();
        news.setTitle("小程序新闻");
        news.setLink("https://example.com/wx");
        news.setPublish_date("2026-10-01 08:00:00");
        news.setFetch_date("2026-10-01 09:00:00");
        wxNewsMapper.insert(news);
        assertThat(news.getArticle_id()).isPositive();

        WxNews saved = wxNewsMapper.findById((int) news.getArticle_id());
        assertThat(saved.getTitle()).isEqualTo("小程序新闻");
        assertThat(saved.getPublish_date()).startsWith("2026-10-01 08:00");
        assertThat(wxNewsMapper.findRecent50()).extracting(WxNews::getArticle_id).contains(news.getArticle_id());

        saved.setTitle("改过的标题");
        wxNewsMapper.update(saved);
        assertThat(wxNewsMapper.findById((int) news.getArticle_id()).getTitle()).isEqualTo("改过的标题");

        wxNewsMapper.delete((int) news.getArticle_id());
        assertThat(wxNewsMapper.findById((int) news.getArticle_id())).isNull();
    }
}
