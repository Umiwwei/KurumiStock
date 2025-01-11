package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Data
@TableName("news")
public class News {
    @TableId(type = IdType.AUTO)
    private Integer newsId;
    private String title;
    private String content;
    private String source;
    private String author;
    private String category;
    private String keywords;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    private String sentiment;
    private Integer readCount;
    private BigDecimal recommendScore;
}

