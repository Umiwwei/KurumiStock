package com.xinwei.kurumistock.service;


import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.extension.service.IService;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.xinwei.kurumistock.mapper.RssSourceMapper;
import com.xinwei.kurumistock.model.RssSource;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

@Service
public class RssSourceService extends ServiceImpl<RssSourceMapper, RssSource> implements IService<RssSource> {

    // 添加新的RSS源
    public boolean addRssSource(RssSource rssSource) {
        return this.save(rssSource);
    }

    // 更新RSS源信息
    public boolean updateRssSource(RssSource rssSource) {
        return this.updateById(rssSource);
    }

    // 根据分类获取RSS源
    public List<RssSource> getRssSourcesByCategory(String category) {
        QueryWrapper<RssSource> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("category", category);
        return this.list(queryWrapper);
    }

    // 获取活跃的RSS源
    public List<RssSource> getActiveRssSources() {
        QueryWrapper<RssSource> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("is_active", true);
        return this.list(queryWrapper);
    }

    // 分页获取RSS源
    public IPage<RssSource> getRssSourcesPaged(int pageNum, int pageSize) {
        Page<RssSource> page = new Page<>(pageNum, pageSize);
        return this.page(page);
    }

    // 根据语言获取RSS源
    public List<RssSource> getRssSourcesByLanguage(String language) {
        QueryWrapper<RssSource> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("language", language);
        return this.list(queryWrapper);
    }

    // 更新RSS源的最后抓取时间
    public boolean updateLastFetchTime(Integer sourceId, LocalDateTime lastFetchTime) {
        RssSource rssSource = this.getById(sourceId);
        if (rssSource != null) {
            rssSource.setLastFetchTime(lastFetchTime);
            return this.updateById(rssSource);
        }
        return false;
    }

    // 增加RSS源错误计数
    public boolean incrementErrorCount(Integer sourceId) {
        RssSource rssSource = this.getById(sourceId);
        if (rssSource != null) {
            rssSource.setErrorCount(rssSource.getErrorCount() + 1);
            return this.updateById(rssSource);
        }
        return false;
    }

    // 更新可靠性分数
    public boolean updateReliabilityScore(Integer sourceId, BigDecimal score) {
        RssSource rssSource = this.getById(sourceId);
        if (rssSource != null) {
            rssSource.setReliabilityScore(score);
            return this.updateById(rssSource);
        }
        return false;
    }

    // 禁用RSS源
    public boolean disableRssSource(Integer sourceId) {
        RssSource rssSource = this.getById(sourceId);
        if (rssSource != null) {
            rssSource.setIsActive(false);
            return this.updateById(rssSource);
        }
        return false;
    }

    // 启用RSS源
    public boolean enableRssSource(Integer sourceId) {
        RssSource rssSource = this.getById(sourceId);
        if (rssSource != null) {
            rssSource.setIsActive(true);
            return this.updateById(rssSource);
        }
        return false;
    }

    // 获取低可靠性的RSS源
    public List<RssSource> getLowReliabilityRssSources(BigDecimal threshold) {
        QueryWrapper<RssSource> queryWrapper = new QueryWrapper<>();
        queryWrapper.lt("reliability_score", threshold);
        return this.list(queryWrapper);
    }
}
