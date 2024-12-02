package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.xinwei.kurumistock.model.RssSource;
import com.xinwei.kurumistock.service.RssSourceService;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.math.BigDecimal;
import java.util.List;

@RestController
@RequestMapping("/rss-sources")
public class RssSourceController {

    @Autowired
    private RssSourceService rssSourceService;

    // 查询所有RSS源
    @GetMapping
    public List<RssSource> listRssSources() {
        return rssSourceService.list();
    }

    // 根据ID查询RSS源
    @GetMapping("/{sourceId}")
    public RssSource getRssSourceById(@PathVariable Integer sourceId) {
        return rssSourceService.getById(sourceId);
    }

    // 新增RSS源
    @PostMapping
    public boolean addRssSource(@RequestBody RssSource rssSource) {
        return rssSourceService.addRssSource(rssSource);
    }

    // 更新RSS源
    @PutMapping
    public boolean updateRssSource(@RequestBody RssSource rssSource) {
        return rssSourceService.updateRssSource(rssSource);
    }

    // 删除RSS源
    @DeleteMapping("/{sourceId}")
    public boolean deleteRssSource(@PathVariable Integer sourceId) {
        return rssSourceService.removeById(sourceId);
    }


    // 禁用RSS源
    @PutMapping("/{sourceId}/disable")
    public boolean disableRssSource(@PathVariable Integer sourceId) {
        RssSource rssSource = rssSourceService.getById(sourceId);
        if (rssSource != null) {
            rssSourceService.disableRssSource(sourceId);
            return rssSourceService.updateById(rssSource);
        }
        return false;
    }

    // 启用RSS源
    @PutMapping("/{sourceId}/enable")
    public boolean enableRssSource(@PathVariable Integer sourceId) {
        RssSource rssSource = rssSourceService.getById(sourceId);
        if (rssSource != null) {
            rssSourceService.enableRssSource(sourceId);
            return rssSourceService.updateById(rssSource);
        }
        return false;
    }

}
