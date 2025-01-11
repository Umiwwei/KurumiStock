package com.xinwei.kurumistock.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.extension.service.IService;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.xinwei.kurumistock.mapper.NewsMapper;
import com.xinwei.kurumistock.model.News;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;
import java.util.stream.Collectors;


@Service
public class NewsService extends ServiceImpl<NewsMapper, News> implements IService<News> {

    // 方法1：获取全部新闻（无分页）
    public List<News> getAllNews() {
        return this.list();
    }

    // 方法2：获取全部新闻（分页）
    public IPage<News> getAllNewsPaged(int pageNum, int pageSize) {
        Page<News> page = new Page<>(pageNum, pageSize);
        return this.page(page);
    }

    // 方法3：获取全部新闻（按创建时间倒序排序）
    public List<News> getAllNewsSortedByCreateTime() {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.orderByDesc("create_time");
        return this.list(queryWrapper);
    }

    // 方法4：获取全部新闻（分页，并按创建时间倒序）
    public IPage<News> getAllNewsPagedAndSorted(int pageNum, int pageSize) {
        Page<News> page = new Page<>(pageNum, pageSize);
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.orderByDesc("create_time");
        return this.page(page, queryWrapper);
    }

    // 方法5：获取全部新闻数量
    public long getTotalNewsCount() {
        return this.count();
    }

    // 增加阅读计数
    public boolean incrementReadCount(Integer newsId) {
        News news = this.getById(newsId);
        if (news != null) {
            news.setReadCount(news.getReadCount() + 1);
            return this.updateById(news);
        }
        return false;
    }

    // 根据类别查询新闻
    public List<News> getNewsByCategory(String category) {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("category", category);
        return this.list(queryWrapper);
    }

    // 获取最近N天的新闻
    public List<News> getRecentNews(int days) {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.ge("create_time", LocalDateTime.now().minusDays(days));
        return this.list(queryWrapper);
    }

    // 获取阅读数最高的新闻
    public List<News> getTopReadNews(int limit) {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.orderByDesc("read_count");
        queryWrapper.last("LIMIT " + limit);
        return this.list(queryWrapper);
    }

    // 按推荐分数获取新闻
    public List<News> getNewsByRecommendScore(BigDecimal minScore) {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.ge("recommend_score", minScore);
        return this.list(queryWrapper);
    }

    // 根据关键词搜索新闻
    public List<News> searchNewsByKeywords(String keywords) {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.like("keywords", keywords);
        return this.list(queryWrapper);
    }

    // 按情感分类统计新闻数量
    public long countBySentiment(String sentiment) {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("sentiment", sentiment);
        return this.count(queryWrapper);
    }

    // 按作者获取新闻
    public List<News> getNewsByAuthor(String author) {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("author", author);
        return this.list(queryWrapper);
    }

    // 按来源获取新闻
    public List<News> getNewsBySource(String source) {
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("source", source);
        return this.list(queryWrapper);
    }

    // 批量更新新闻推荐分数
    public boolean batchUpdateRecommendScore(List<Integer> newsIds, BigDecimal score) {
        return this.lambdaUpdate()
                .in(News::getNewsId, newsIds)
                .set(News::getRecommendScore, score)
                .update();
    }

    // 获取今日热点新闻（阅读数超过平均水平）
    public List<News> getTodayHotNews() {
        // 计算今日平均阅读数
        QueryWrapper<News> queryWrapper = new QueryWrapper<>();
        queryWrapper.ge("create_time", LocalDateTime.now().withHour(0).withMinute(0).withSecond(0));

        List<News> todayNews = this.list(queryWrapper);

        // 计算平均阅读数
        double averageReadCount = todayNews.stream()
                .mapToInt(News::getReadCount)
                .average()
                .orElse(0.0);

        // 过滤出高于平均阅读数的新闻
        return todayNews.stream()
                .filter(news -> news.getReadCount() > averageReadCount)
                .collect(Collectors.toList());
    }

    // 软删除新闻（将新闻设为不可见，而不是物理删除）
    public boolean softDeleteNews(Integer newsId) {
        // 这里假设有一个is_deleted字段，实际使用时需要在News实体和数据库中添加该字段
        return this.lambdaUpdate()
                .eq(News::getNewsId, newsId)
                .set(News::getUpdateTime, LocalDateTime.now())
                // .set(News::getIsDeleted, true)  // 需要在实体中添加isDeleted字段
                .update();
    }
}

