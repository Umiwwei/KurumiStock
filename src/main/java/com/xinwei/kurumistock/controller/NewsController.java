package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.model.News;
import com.xinwei.kurumistock.model.Stock;
import com.xinwei.kurumistock.service.NewsService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.math.BigDecimal;
import java.util.List;

@RestController
@RequestMapping("/news")
@CrossOrigin(origins = "http://localhost:5173")
public class NewsController {

    @Autowired
    private NewsService newsService;

    // 获取所有新闻（不分页）
    @GetMapping("/all")
    public List<News> getAllNews() {
        return newsService.getAllNews();
    }

    // 获取分页新闻
    @GetMapping("/page")
    public IPage<News> getAllNewsPaged(
            @RequestParam(defaultValue = "1") int pageNum,
            @RequestParam(defaultValue = "10") int pageSize
    ) {
        return newsService.getAllNewsPaged(pageNum, pageSize);
    }

    // 获取按创建时间排序的所有新闻
    @GetMapping("/sorted")
    public List<News> getAllNewsSortedByCreateTime() {
        return newsService.getAllNewsSortedByCreateTime();
    }

    // 获取分页并按创建时间排序的新闻
    @GetMapping("/page/sorted")
    public IPage<News> getAllNewsPagedAndSorted(
            @RequestParam(defaultValue = "1") int pageNum,
            @RequestParam(defaultValue = "10") int pageSize
    ) {
        return newsService.getAllNewsPagedAndSorted(pageNum, pageSize);
    }

    @GetMapping("/{id}")
    public News getNewsById(@PathVariable Integer id) {
        return newsService.getById(id);
    }

    // 获取新闻总数
    @GetMapping("/count")
    public long getTotalNewsCount() {
        return newsService.getTotalNewsCount();
    }

    // 根据类别获取新闻
    @GetMapping("/category/{category}")
    public List<News> getNewsByCategory(@PathVariable String category) {
        return newsService.getNewsByCategory(category);
    }

    // 获取最近N天的新闻
    @GetMapping("/recent")
    public List<News> getRecentNews(@RequestParam(defaultValue = "7") int days) {
        return newsService.getRecentNews(days);
    }

    // 获取阅读数最高的新闻
    @GetMapping("/top-read")
    public List<News> getTopReadNews(@RequestParam(defaultValue = "5") int limit) {
        return newsService.getTopReadNews(limit);
    }

    // 根据推荐分数获取新闻
    @GetMapping("/recommend-score")
    public List<News> getNewsByRecommendScore(@RequestParam BigDecimal minScore) {
        return newsService.getNewsByRecommendScore(minScore);
    }

    // 关键词搜索新闻
    @GetMapping("/search")
    public List<News> searchNewsByKeywords(@RequestParam String keywords) {
        return newsService.searchNewsByKeywords(keywords);
    }

    // 按情感分类统计新闻数量
    @GetMapping("/sentiment-count")
    public long countBySentiment(@RequestParam String sentiment) {
        return newsService.countBySentiment(sentiment);
    }

    // 按作者获取新闻
    @GetMapping("/author/{author}")
    public List<News> getNewsByAuthor(@PathVariable String author) {
        return newsService.getNewsByAuthor(author);
    }

    // 按来源获取新闻
    @GetMapping("/source/{source}")
    public List<News> getNewsBySource(@PathVariable String source) {
        return newsService.getNewsBySource(source);
    }

    // 获取今日热点新闻
    @GetMapping("/hot-today")
    public List<News> getTodayHotNews() {
        return newsService.getTodayHotNews();
    }

    // 批量更新推荐分数
    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/batch-recommend-score")
    public boolean batchUpdateRecommendScore(
            @RequestParam List<Integer> newsIds,
            @RequestParam BigDecimal score
    ) {
        return newsService.batchUpdateRecommendScore(newsIds, score);
    }

    // 软删除新闻
    @PreAuthorize("hasRole('ADMIN')")
    @DeleteMapping("/soft-delete/{newsId}")
    public boolean softDeleteNews(@PathVariable Integer newsId) {
        return newsService.softDeleteNews(newsId);
    }
}
