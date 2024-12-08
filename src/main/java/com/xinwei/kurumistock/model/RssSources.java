package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Data
@TableName("rss_sources")
public class RssSources {
    @TableId(type = IdType.AUTO)
    private Integer sourceId;

    private String name;
    private String url;
    private String category;
    private Boolean isActive;
    private LocalDateTime lastFetchTime;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    private String sourceType;
    private String language;
    private BigDecimal reliabilityScore;
    private Integer errorCount;
}
