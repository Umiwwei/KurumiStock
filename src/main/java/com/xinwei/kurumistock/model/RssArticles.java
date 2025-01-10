package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Data
@TableName("rss_articles")
public class RssArticles {
    @TableId(type = IdType.AUTO)
    private Long articleId;
    private Integer sourceId;
    private String title;
    private String link;
    private String description;
    private String content;
    private LocalDateTime publishDate;
    private LocalDateTime fetchDate;
    private String category;
    private String tags;
    private String author;
    private String language;
    private Integer wordCount;
    private BigDecimal qualityScore;
    private Boolean isImportant;
}