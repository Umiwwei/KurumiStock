package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.assist.ISqlRunner;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.extension.activerecord.AbstractModel;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.mapper.RssArticlesMapper;
import com.xinwei.kurumistock.mapper.RssSourcesMapper;
import com.xinwei.kurumistock.mapper.RssFetchLogsMapper;
import com.xinwei.kurumistock.model.RssArticles;
import com.xinwei.kurumistock.model.RssFetchLogs;
import com.xinwei.kurumistock.model.RssSources;
import com.xinwei.kurumistock.service.RssFetchService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.util.StringUtils;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import lombok.extern.slf4j.Slf4j;

import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Slf4j
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/rss")
public class RssController {

    @Autowired
    private RssFetchService rssFetchService;

    @Autowired
    private RssSourcesMapper sourcesMapper;

    @Autowired
    private RssArticlesMapper articlesMapper;

    @Autowired
    private RssFetchLogsMapper fetchLogsMapper;
    /**
     * 手动触发RSS抓取
     */
    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping("/fetch")
    public ResponseEntity<String> manualFetch() {
        try {
            rssFetchService.fetchRssSources();
            return ResponseEntity.ok("RSS抓取成功");
        } catch (Exception e) {
            log.error("RSS抓取失败", e);
            return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
                    .body("RSS抓取失败: " + e.getMessage());
        }
    }

    /**
     * 添加RSS源
     */
    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping("/source")
    public ResponseEntity<RssSources> addRssSource(@RequestBody RssSources source) {
        source.setCreateTime(LocalDateTime.now());
        source.setUpdateTime(LocalDateTime.now());
        source.setIsActive(true);
        sourcesMapper.insert(source);
        return ResponseEntity.ok(source);
    }

    /**
     * 更新RSS源
     */
    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/source/{sourceId}")
    public ResponseEntity<RssSources> updateRssSource(
            @PathVariable Integer sourceId,
            @RequestBody RssSources source) {
        source.setSourceId(sourceId);
        source.setUpdateTime(LocalDateTime.now());
        sourcesMapper.updateById(source);
        return ResponseEntity.ok(source);
    }

    /**
     * 禁用RSS源
     */
    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/source/{sourceId}/disable")
    public ResponseEntity<String> disableRssSource(@PathVariable Integer sourceId) {
        RssSources source = sourcesMapper.selectById(sourceId);
        if (source == null) {
            return ResponseEntity.notFound().build();
        }
        source.setIsActive(false);
        sourcesMapper.updateById(source);
        return ResponseEntity.ok("RSS源已禁用");
    }

    /**
     * 分页查询文章
     */
    @GetMapping("/articles")
    public ResponseEntity<Page<RssArticles>> listArticles(
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "10") int size,
            @RequestParam(required = false) String category,
            @RequestParam(required = false) String author) {

        // 构建查询条件
        QueryWrapper<RssArticles> queryWrapper = new QueryWrapper<>();
        if (StringUtils.hasText(category)) {
            queryWrapper.eq("category", category);
        }
        if (StringUtils.hasText(author)) {
            queryWrapper.eq("author", author);
        }

        // 按发布时间倒序
        queryWrapper.orderByDesc("publish_date");

        // 分页查询
        Page<RssArticles> pageResult = new Page<>(page, size);
        Page<RssArticles> result = articlesMapper.selectPage(pageResult, queryWrapper);

        return ResponseEntity.ok(result);
    }

    /**
     * 获取RSS源列表（含源地址和抓取状态，只在管理员的「资讯源」页面使用）
     */
    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/sources")
    public ResponseEntity<List<RssSources>> listRssSources() {
        QueryWrapper<RssSources> queryWrapper = new QueryWrapper<>();
        queryWrapper.orderByDesc("create_time");
        return ResponseEntity.ok(sourcesMapper.selectList(queryWrapper));
    }

    /**
     * 获取单篇文章详情
     */
    @GetMapping("/article/{articleId}")
    public ResponseEntity<RssArticles> getArticleDetail(@PathVariable Long articleId) {
        RssArticles article = articlesMapper.selectById(articleId);
        if (article == null) {
            return ResponseEntity.notFound().build();
        }
        return ResponseEntity.ok(article);
    }

    /**
     * 统计文章数量
     */
    @GetMapping("/stats")
    public ResponseEntity<Map<String, Object>> getArticleStats() {
        Map<String, Object> stats = new HashMap<>();

        // 总文章数
        stats.put("totalArticles", articlesMapper.selectCount(null));

        // 按分类统计
        QueryWrapper<RssArticles> categoryWrapper = new QueryWrapper<>();
        categoryWrapper.select("category, COUNT(*) as count")
                .groupBy("category");
        List<Map<String, Object>> categoryStats = articlesMapper.selectMaps(categoryWrapper);
        stats.put("categoryStats", categoryStats);

        return ResponseEntity.ok(stats);
    }

    //统计抓取次数
    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/fetch-stats")
    public ResponseEntity<Map<String, Object>> getFetchStats() {
        Map<String, Object> stats = new HashMap<>();

        // 总抓取次数
        QueryWrapper<RssFetchLogs> totalWrapper = new QueryWrapper<>();
        Long totalFetches = fetchLogsMapper.selectCount(totalWrapper);
        stats.put("totalFetches", totalFetches);

        // 成功率计算
        QueryWrapper<RssFetchLogs> successWrapper = new QueryWrapper<>();
        successWrapper.eq("status", "SUCCESS");
        Long successFetches = fetchLogsMapper.selectCount(successWrapper);

        double successRate = totalFetches > 0 ?
                (double) successFetches / totalFetches * 100 : 0;
        stats.put("successRate", String.format("%.2f", successRate));

        // 总抓取文章数
        stats.put("totalArticlesFetched", fetchLogsMapper.selectCount(null));

        return ResponseEntity.ok(stats);
    }


    /**
     * 分页查询抓取记录（含失败原因）
     */
    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/fetch-records")
    public ResponseEntity<Page<RssFetchLogs>> listFetchRecords(
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "10") int size,
            @RequestParam(required = false) String status
    ) {
        // 构建查询条件
        QueryWrapper<RssFetchLogs> queryWrapper = new QueryWrapper<>();

        // 如果传入状态，则按状态过滤
        if (StringUtils.hasText(status)) {
            queryWrapper.eq("status", status.toUpperCase());
        }

        // 按获取时间倒序排序
        queryWrapper.orderByDesc("fetch_time");

        // 分页查询
        Page<RssFetchLogs> pageResult = new Page<>(page, size);
        Page<RssFetchLogs> result = fetchLogsMapper.selectPage(pageResult, queryWrapper);

        return ResponseEntity.ok(result);
    }
    

}
