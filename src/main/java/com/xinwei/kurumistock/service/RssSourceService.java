package com.xinwei.kurumistock.service;


import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.extension.service.IService;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.xinwei.kurumistock.mapper.RssSourcesMapper;
import com.xinwei.kurumistock.model.RssSources;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

@Service
public class RssSourceService extends ServiceImpl<RssSourcesMapper, RssSources> implements IService<RssSources> {

    // 添加新的RSS源
    public boolean addRssSource(RssSources rssSources) {
        return this.save(rssSources);
    }

    // 更新RSS源信息
    public boolean updateRssSource(RssSources rssSources) {
        return this.updateById(rssSources);
    }

    // 根据分类获取RSS源
    public List<RssSources> getRssSourcesByCategory(String category) {
        QueryWrapper<RssSources> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("category", category);
        return this.list(queryWrapper);
    }

    // 获取活跃的RSS源
    public List<RssSources> getActiveRssSources() {
        QueryWrapper<RssSources> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("is_active", true);
        return this.list(queryWrapper);
    }

    // 分页获取RSS源
    public IPage<RssSources> getRssSourcesPaged(int pageNum, int pageSize) {
        Page<RssSources> page = new Page<>(pageNum, pageSize);
        return this.page(page);
    }

    // 根据语言获取RSS源
    public List<RssSources> getRssSourcesByLanguage(String language) {
        QueryWrapper<RssSources> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("language", language);
        return this.list(queryWrapper);
    }

    // 更新RSS源的最后抓取时间
    public boolean updateLastFetchTime(Integer sourceId, LocalDateTime lastFetchTime) {
        RssSources rssSources = this.getById(sourceId);
        if (rssSources != null) {
            rssSources.setLastFetchTime(lastFetchTime);
            return this.updateById(rssSources);
        }
        return false;
    }

    // 增加RSS源错误计数
    public boolean incrementErrorCount(Integer sourceId) {
        RssSources rssSources = this.getById(sourceId);
        if (rssSources != null) {
            rssSources.setErrorCount(rssSources.getErrorCount() + 1);
            return this.updateById(rssSources);
        }
        return false;
    }

    // 更新可靠性分数
    public boolean updateReliabilityScore(Integer sourceId, BigDecimal score) {
        RssSources rssSources = this.getById(sourceId);
        if (rssSources != null) {
            rssSources.setReliabilityScore(score);
            return this.updateById(rssSources);
        }
        return false;
    }

    // 禁用RSS源
    public boolean disableRssSource(Integer sourceId) {
        RssSources rssSources = this.getById(sourceId);
        if (rssSources != null) {
            rssSources.setIsActive(false);
            return this.updateById(rssSources);
        }
        return false;
    }

    // 启用RSS源
    public boolean enableRssSource(Integer sourceId) {
        RssSources rssSources = this.getById(sourceId);
        if (rssSources != null) {
            rssSources.setIsActive(true);
            return this.updateById(rssSources);
        }
        return false;
    }

    // 获取低可靠性的RSS源
    public List<RssSources> getLowReliabilityRssSources(BigDecimal threshold) {
        QueryWrapper<RssSources> queryWrapper = new QueryWrapper<>();
        queryWrapper.lt("reliability_score", threshold);
        return this.list(queryWrapper);
    }
}
