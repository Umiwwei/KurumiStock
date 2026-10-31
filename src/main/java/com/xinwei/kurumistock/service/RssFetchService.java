package com.xinwei.kurumistock.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.rometools.rome.feed.synd.SyndEntry;
import com.rometools.rome.feed.synd.SyndFeed;
import com.rometools.rome.io.SyndFeedInput;
import com.rometools.rome.io.XmlReader;
import com.xinwei.kurumistock.mapper.RssArticlesMapper;
import com.xinwei.kurumistock.mapper.RssFetchLogsMapper;
import com.xinwei.kurumistock.mapper.RssSourcesMapper;
import com.xinwei.kurumistock.model.RssArticles;
import com.xinwei.kurumistock.model.RssFetchLogs;
import com.xinwei.kurumistock.model.RssSources;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.net.URL;
import java.net.URLConnection;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.List;

@Service
@Slf4j
public class RssFetchService {
    @Autowired
    private RssSourcesMapper sourcesMapper;

    @Autowired
    private RssArticlesMapper articlesMapper;

    @Autowired
    private RssFetchLogsMapper fetchLogsMapper;

    // 抓取超时：调度线程是共享的，一个卡住的源不能一直占着它
    private static final int CONNECT_TIMEOUT_MS = 10_000;
    private static final int READ_TIMEOUT_MS = 30_000;

    @Scheduled(fixedDelayString = "${app.rss.fetch-delay-ms:600000}", initialDelayString = "${app.rss.fetch-initial-delay-ms:60000}")
    public void fetchRssSources() {
        List<RssSources> activeSources = sourcesMapper.selectActiveSources();

        for (RssSources source : activeSources) {
            long startTime = System.currentTimeMillis();
            RssFetchLogs fetchLog = new RssFetchLogs();
            fetchLog.setSourceId(source.getSourceId());

            try {
                URLConnection connection = new URL(source.getUrl()).openConnection();
                connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
                connection.setReadTimeout(READ_TIMEOUT_MS);
                SyndFeedInput input = new SyndFeedInput();
                SyndFeed feed;
                try (XmlReader reader = new XmlReader(connection)) {
                    feed = input.build(reader);
                }

                List<RssArticles> articles = new ArrayList<>();

                for (SyndEntry entry : feed.getEntries()) {
                    try {
                        RssArticles article = convertEntryToArticle(entry, source);

                        // 使用 MyBatis-Plus 的 insertOrUpdate 方法
                        QueryWrapper<RssArticles> queryWrapper = new QueryWrapper<>();
                        queryWrapper.eq("link", article.getLink());
                        RssArticles existingArticle = articlesMapper.selectOne(queryWrapper);

                        if (existingArticle == null) {
                            // 新文章，直接插入
                            articlesMapper.insert(article);
                        } else {
                            // 更新已存在的文章
                            article.setArticleId(existingArticle.getArticleId());
                            articlesMapper.updateById(article);
                        }

                        articles.add(article);
                    } catch (Exception entryEx) {
                        log.warn("Error parsing entry from source {}: {}",
                                source.getName(), entryEx.getMessage());
                    }
                }

                // 记录获取日志
                fetchLog.setStatus("SUCCESS");
                fetchLog.setArticlesFetched(articles.size());
                fetchLog.setExecutionTimeMs((int)(System.currentTimeMillis() - startTime));
                fetchLogsMapper.insert(fetchLog);

                // 更新源的最后获取时间
                source.setLastFetchTime(LocalDateTime.now());
                sourcesMapper.updateById(source);

            } catch (Exception e) {
                log.error("Error fetching RSS from source {}: {}", source.getName(), e.getMessage(), e);

                // 记录错误日志
                fetchLog.setStatus("ERROR");
                fetchLog.setErrorMessage(e.getMessage());
                fetchLogsMapper.insert(fetchLog);

                // 更新源的错误计数
                source.setErrorCount(source.getErrorCount() + 1);
                sourcesMapper.updateById(source);
            }
        }
    }



    private RssArticles convertEntryToArticle(SyndEntry entry, RssSources source) {
        RssArticles article = new RssArticles();
        article.setSourceId(source.getSourceId());
        article.setTitle(entry.getTitle());
        article.setLink(entry.getLink());

        // 处理描述可能为空的情况
        if (entry.getDescription() != null) {
            article.setDescription(entry.getDescription().getValue());
        } else {
            article.setDescription("");
        }

        // 处理发布日期可能为空的情况
        if (entry.getPublishedDate() != null) {
            article.setPublishDate(entry.getPublishedDate().toInstant()
                    .atZone(ZoneId.systemDefault()).toLocalDateTime());
        } else {
            // 如果没有发布日期，使用当前时间
            article.setPublishDate(LocalDateTime.now());
        }

        // 处理作者可能为空的情况
        article.setAuthor(StringUtils.hasText(entry.getAuthor()) ? entry.getAuthor() : "未知作者");

        article.setCategory(source.getCategory());
        article.setLanguage(source.getLanguage());

        return article;
    }


    private RssFetchLogs createFetchLog(RssSources source, int articleCount, long startTime) {
        RssFetchLogs log = new RssFetchLogs();
        log.setSourceId(source.getSourceId());
        log.setStatus("SUCCESS");
        log.setArticlesFetched(articleCount);
        log.setExecutionTimeMs((int)(System.currentTimeMillis() - startTime));
        return log;
    }

    private RssFetchLogs createErrorLog(RssSources source, Exception e) {
        RssFetchLogs log = new RssFetchLogs();
        log.setSourceId(source.getSourceId());
        log.setStatus("ERROR");
        log.setErrorMessage(e.getMessage());
        return log;
    }
}
